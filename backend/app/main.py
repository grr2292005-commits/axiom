from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.adapters.crawler import check_firecrawl_reachable
from app.adapters.domain_utils import normalize_domain, normalize_person_name
from app.adapters.llm import llm_adapter
from app.adapters.pingutil import is_pingutil_configured
from app.adapters.search import check_searxng_reachable, get_searxng_health
from app.adapters.verifier import verify_email
from app.config import settings
from app.database import SessionLocal, get_db, init_db
from app.models import (
    Batch,
    Campaign,
    Claim,
    Company,
    CompanyDomain,
    CompanySignal,
    CrawlJob,
    Email,
    EmailPattern,
    EmailVerification,
    EmploymentHistory,
    Person,
    QualificationScore,
    Source,
    SuppressionRecord,
)
from app.schemas import (
    CampaignCreate,
    CampaignOut,
    CampaignUpdate,
    ImportDomainsRequest,
    LookupRequest,
    SuppressionCreate,
    SystemStatusOut,
)
from app.seed import seed_default_campaigns
from app.services.scoring import recompute_campaign_scores
from app.worker import enqueue_job


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        seed_default_campaigns(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="Axiom",
    version="1.0.0",
    description="Axiom — Evidence-backed decision-maker intelligence.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _best_person_email(emails: List[Email]) -> Optional[Email]:
    if not emails:
        return None
    rank = {"discovered": 3, "inferred": 2, "unknown": 1, "suppressed": 0}
    # Always prefer personal (non-role) emails over generic role addresses
    return sorted(
        emails,
        key=lambda e: (
            0 if e.is_suppressed else 1,
            0 if e.is_role_address else 1,
            rank.get(e.classification, 0),
            e.contact_confidence,
        ),
        reverse=True,
    )[0]


def _pick_campaign(db: Session, campaign_id: Optional[int]) -> Optional[Campaign]:
    if campaign_id:
        c = db.query(Campaign).filter(Campaign.id == campaign_id).first()
        if c:
            return c
    c = db.query(Campaign).filter(Campaign.is_default.is_(True)).first()
    if c:
        return c
    return db.query(Campaign).order_by(Campaign.id.asc()).first()


# --- Health & System Diagnostics ---


def _match_person_query(full_name: str, query: str) -> tuple[Optional[str], int]:
    """Return ('exact' | 'partial' | None, sort_rank_score)."""
    q = normalize_person_name(query or "")
    if not q:
        return None, 0
    fn = normalize_person_name(full_name or "")
    if not fn:
        return None, 0
    if fn == q:
        return "exact", 100
    q_parts = q.split()
    f_parts = fn.split()
    if all(qp in f_parts for qp in q_parts):
        return "exact" if len(q_parts) >= 2 else "partial", 90 if len(q_parts) >= 2 else 75
    if q in fn or (q_parts and any(fp.startswith(q_parts[0]) for fp in f_parts)):
        return "partial", 60
    return None, 0


def _build_lookup_results(
    db: Session,
    canonical_domain: str,
    person_name: Optional[str],
    campaign_id: Optional[int],
) -> Optional[dict]:
    company = db.query(Company).filter(Company.canonical_domain == canonical_domain).first()
    if not company:
        return None

    campaign = _pick_campaign(db, campaign_id)
    sources = db.query(Source).filter(Source.company_id == company.id).all()
    src_map = {s.id: s for s in sources}
    patterns = (
        db.query(EmailPattern)
        .filter(EmailPattern.company_id == company.id)
        .order_by(desc(EmailPattern.support_count))
        .all()
    )

    # All people at this company with campaign scores
    emps = (
        db.query(EmploymentHistory, Person)
        .join(Person, Person.id == EmploymentHistory.person_id)
        .filter(EmploymentHistory.company_id == company.id, EmploymentHistory.is_current.is_(True))
        .all()
    )

    people_items = []
    seen_people = set()
    any_name_match = False

    for emp, person in emps:
        if person.id in seen_people:
            continue
        seen_people.add(person.id)

        qs = None
        if campaign:
            qs = (
                db.query(QualificationScore)
                .filter(
                    QualificationScore.campaign_id == campaign.id,
                    QualificationScore.company_id == company.id,
                    QualificationScore.person_id == person.id,
                )
                .first()
            )

        p_emails = (
            db.query(Email)
            .filter(Email.company_id == company.id, Email.person_id == person.id)
            .all()
        )
        best = _best_person_email(p_emails)
        e_type = "suppressed" if (best and best.is_suppressed) else (best.classification if best else "unknown")
        v_status = best.verification_status if best else "not_checked"

        emp_src = src_map.get(emp.source_id) if emp.source_id else None
        em_src = src_map.get(best.source_id) if (best and best.source_id) else None
        source_urls = list(dict.fromkeys([u for u in [emp_src.url if emp_src else None, em_src.url if em_src else None] if u]))

        latest_verif = best.verifications[0] if (best and best.verifications) else None
        raw_v = (latest_verif.raw_result_json or {}) if latest_verif else {}
        verif_detail = (
            {
                "syntax_ok": latest_verif.syntax_ok,
                "dns_ok": latest_verif.dns_ok,
                "mx_ok": latest_verif.mx_ok,
                "mail_provider": latest_verif.mail_provider,
                "is_disposable": latest_verif.is_disposable,
                "smtp_status": latest_verif.smtp_status,
                "catch_all_status": latest_verif.catch_all_status,
                "external_status": latest_verif.external_status or "",
                "verification_source": str(raw_v.get("verification_source") or latest_verif.provider or "local_dns"),
                "pingutil": raw_v.get("pingutil"),
                "has_spf": bool(raw_v.get("has_spf")),
                "has_dmarc": bool(raw_v.get("has_dmarc")),
                "dmarc_policy": str(raw_v.get("dmarc_policy") or ""),
                "verified_checks": list(raw_v.get("verified_checks") or []),
                "unverified_checks": list(raw_v.get("unverified_checks") or []),
                "limitation": str(raw_v.get("limitation") or ""),
                "checked_at": latest_verif.checked_at.isoformat(),
            }
            if latest_verif
            else None
        )

        # Clear human-readable quality explanation (why this contact IS or IS NOT high quality)
        is_dm = emp.seniority in ("executive", "department_head") or (qs and qs.authority_score >= 70)
        if best and best.is_suppressed:
            quality_reason = "Suppressed — do not contact."
        elif best and best.is_role_address:
            quality_reason = "Not high quality: Generic role inbox only — not a personal decision-maker email."
        elif best and best.classification == "discovered" and is_dm:
            quality_reason = "High quality: Decision-maker with directly discovered personal email."
        elif best and best.classification == "discovered":
            quality_reason = "Direct discovered personal email; lower decision-making authority."
        elif best and best.classification == "inferred" and is_dm:
            quality_reason = f"Medium-high: Decision-maker with evidence-backed inferred email ({best.pattern_used}, {best.pattern_support_count} sample(s))."
        elif best and best.classification == "inferred":
            quality_reason = f"Inferred pattern candidate ({best.pattern_used}) — not directly observed."
        elif is_dm:
            quality_reason = "High-authority decision-maker, but no personal email confirmed on public pages yet."
        else:
            quality_reason = "Limited authority and no personal email discovered."

        match_kind, match_score = _match_person_query(person.full_name, person_name or "")
        if match_kind:
            any_name_match = True

        people_items.append({
            "person_id": person.id,
            "company_id": company.id,
            "full_name": person.full_name,
            "title": emp.title,
            "department": emp.department,
            "seniority": emp.seniority,
            "email_id": best.id if best else None,
            "email": best.address if best else None,
            "email_type": e_type,
            "is_role_address": best.is_role_address if best else False,
            "is_high_quality_contact": bool(best and not best.is_role_address and not best.is_suppressed and best.classification in ("discovered", "inferred")),
            "quality_reason": quality_reason,
            "pattern_used": best.pattern_used if best else "",
            "pattern_support_count": best.pattern_support_count if best else 0,
            "verification_status": v_status,
            "verification_detail": verif_detail,
            "contact_confidence_score": qs.contact_confidence_score if qs else (best.contact_confidence if best else 0.0),
            "authority_score": qs.authority_score if qs else 0.0,
            "service_relevance_score": qs.service_relevance_score if qs else 0.0,
            "company_fit_score": qs.company_fit_score if qs else 0.0,
            "evidence_score": qs.evidence_score if qs else 0.0,
            "overall_score": qs.overall_score if qs else 0.0,
            "outreach_priority": qs.outreach_priority if qs else "medium",
            "rationale": qs.rationale if qs else "",
            "source_urls": source_urls,
            "evidence_excerpt": emp.evidence_excerpt,
            "profile_urls": person.profile_urls_json or {},
            "last_checked": (best.last_checked_at.isoformat() if (best and best.last_checked_at) else emp.observed_at.isoformat()),
            "name_match": match_kind,
            "name_match_score": match_score,
        })

    # Sort: exact/partial name match -> personal discovered email -> personal inferred -> overall score
    people_items.sort(
        key=lambda x: (
            x["name_match_score"],
            1 if (x["email_type"] == "discovered" and not x["is_role_address"]) else 0,
            x["overall_score"],
            x["service_relevance_score"],
        ),
        reverse=True,
    )

    # Role/general company emails — prioritize owner/founder/ceo/director emails FIRST!
    role_rows = (
        db.query(Email)
        .filter(
            Email.company_id == company.id,
            Email.is_role_address.is_(True),
            Email.is_suppressed.is_(False),
        )
        .all()
    )

    def _role_priority(addr: str) -> int:
        loc = addr.split("@", 1)[0].lower()
        if any(k in loc for k in ("founder", "ceo", "owner", "president", "director", "partner")):
            return 3
        if any(k in loc for k in ("press", "media", "sales", "business", "hello", "contact", "info")):
            return 2
        if any(k in loc for k in ("support", "help", "team", "careers")):
            return 1
        return 0

    role_rows.sort(key=lambda r: (_role_priority(r.address), r.contact_confidence), reverse=True)

    # Determine extraction method(s) used on this company's claims (llm_local vs heuristic!)
    recent_claims = (
        db.query(Claim)
        .filter(
            ((Claim.subject_type == "company") & (Claim.subject_id == company.id))
            | ((Claim.subject_type == "person") & (Claim.subject_id.in_(seen_people or {-1})))
        )
        .all()
    )
    extraction_methods = sorted(set(cl.extraction_method for cl in recent_claims if cl.extraction_method))
    primary_extractor = (
        "llm_local" if "llm_local" in extraction_methods else
        "llm_openrouter" if "llm_openrouter" in extraction_methods else
        "heuristic"
    )
    role_emails = []
    for re_row in role_rows:
        rsrc = src_map.get(re_row.source_id) if re_row.source_id else None
        lv = re_row.verifications[0] if re_row.verifications else None
        role_emails.append({
            "id": re_row.id,
            "address": re_row.address,
            "classification": re_row.classification,
            "verification_status": re_row.verification_status,
            "contact_confidence": re_row.contact_confidence,
            "mail_provider": lv.mail_provider if lv else "",
            "smtp_status": lv.smtp_status if lv else "skipped",
            "catch_all_status": lv.catch_all_status if lv else "not_checked",
            "limitation": str((lv.raw_result_json or {}).get("limitation") or "") if lv else "",
            "source_url": rsrc.url if rsrc else None,
            "last_checked_at": re_row.last_checked_at.isoformat() if re_row.last_checked_at else None,
        })

    # External web mentions (search_result sources from SearXNG/Serper)
    external_mentions = [
        {
            "title": s.page_title or s.url,
            "url": s.url,
            "snippet": s.excerpt,
            "provider": s.crawl_provider,
            "domain": s.publisher_domain,
        }
        for s in sources
        if s.source_type == "search_result" and s.publisher_domain != company.canonical_domain
    ][:10]

    providers_used = sorted(set(s.crawl_provider for s in sources if s.crawl_provider))

    return {
        "campaign": {"id": campaign.id, "name": campaign.name} if campaign else None,
        "query": {"domain": canonical_domain, "person_name": (person_name or "").strip() or None},
        "person_not_found": bool((person_name or "").strip() and not any_name_match),
        "providers_used": providers_used,
        "extraction_method": primary_extractor,
        "extraction_methods": extraction_methods,
        "company": {
            "id": company.id,
            "name": company.name,
            "canonical_domain": company.canonical_domain,
            "website_url": company.website_url or f"https://{company.canonical_domain}",
            "industry": company.industry,
            "business_model": company.business_model,
            "location": company.location,
            "summary": company.company_summary,
            "social_links": company.social_links_json or {},
            "tech_signals": company.tech_signals_json or [],
            "research_status": company.research_status,
            "sources_count": len(sources),
            "last_researched_at": company.last_researched_at.isoformat() if company.last_researched_at else None,
        },
        "email_patterns": [
            {
                "domain": p.domain,
                "pattern": p.pattern,
                "support_count": p.support_count,
                "total_samples": p.total_samples,
                "consistency_score": p.consistency_score,
                "sample_emails": p.sample_emails_json,
                "exceptions": p.exceptions_json,
            }
            for p in patterns
        ],
        "decision_makers": people_items,
        "role_emails": role_emails,
        "external_mentions": external_mentions,
        "stats": {
            "people_count": len(people_items),
            "discovered_personal": sum(1 for p in people_items if p["email_type"] == "discovered"),
            "inferred_personal": sum(1 for p in people_items if p["email_type"] == "inferred"),
            "role_emails_count": len(role_emails),
            "sources_count": len(sources),
            "external_mentions_count": len(external_mentions),
        },
    }


@app.post("/api/lookup")
def start_lookup(
    payload: LookupRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    domain = normalize_domain(payload.domain)
    if not domain:
        raise HTTPException(status_code=400, detail="Please enter a valid company domain (e.g. cal.com or linear.app).")

    campaign = _pick_campaign(db, payload.campaign_id)
    person_name = (payload.person_name or "").strip() or None

    # Check if we already have fresh cached research within CACHE_TTL_HOURS
    if not payload.force_refresh:
        existing = db.query(Company).filter(Company.canonical_domain == domain).first()
        if existing and existing.research_status in ("complete", "needs_review"):
            src_count = db.query(func.count(Source.id)).filter(Source.company_id == existing.id).scalar() or 0
            is_fresh = True
            if existing.last_researched_at:
                lr = existing.last_researched_at
                if lr.tzinfo is None:
                    lr = lr.replace(tzinfo=timezone.utc)
                age_hours = (datetime.now(timezone.utc) - lr).total_seconds() / 3600.0
                is_fresh = age_hours <= max(1, settings.cache_ttl_hours)
            if src_count > 0 and is_fresh:
                results = _build_lookup_results(db, domain, person_name, campaign.id if campaign else None)
                return {
                    "status": "cached",
                    "job_id": None,
                    "domain": domain,
                    "person_name": person_name,
                    "results": results,
                }

    job = CrawlJob(
        batch_id=None,
        campaign_id=campaign.id if campaign else None,
        input_domain=domain,
        status="queued",
        stage="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    mode = enqueue_job(job.id, background_tasks=background_tasks, run_search_enrichment=payload.run_search)
    return {
        "status": "queued",
        "job_id": job.id,
        "domain": domain,
        "person_name": person_name,
        "dispatch_mode": mode,
        "results": None,
    }


@app.get("/api/lookup/status/{job_id}")
def lookup_status(
    job_id: int,
    person_name: Optional[str] = None,
    campaign_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    job = db.query(CrawlJob).filter(CrawlJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Lookup job not found")

    results = None
    if job.status in ("complete", "partial") and job.company_id:
        comp = db.query(Company).filter(Company.id == job.company_id).first()
        if comp:
            results = _build_lookup_results(db, comp.canonical_domain, person_name, campaign_id or job.campaign_id)

    return {
        "job_id": job.id,
        "domain": job.input_domain,
        "status": job.status,
        "stage": job.stage,
        "provider": job.provider,
        "pages_crawled": job.pages_crawled,
        "people_found": job.people_found,
        "emails_discovered": job.emails_discovered,
        "emails_inferred": job.emails_inferred,
        "duration_ms": job.duration_ms,
        "error_message": job.error_message,
        "logs": (job.log_json or [])[-8:],
        "results": results,
    }


@app.get("/api/lookup/results")
def lookup_results(
    domain: str,
    person_name: Optional[str] = None,
    campaign_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    norm = normalize_domain(domain)
    if not norm:
        raise HTTPException(status_code=400, detail="Invalid domain")
    res = _build_lookup_results(db, norm, person_name, campaign_id)
    if not res:
        raise HTTPException(status_code=404, detail="Domain not researched yet")
    return res


@app.get("/api/health")
def health():
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/api/system/status", response_model=SystemStatusOut)
async def system_status():
    fc_ok = await check_firecrawl_reachable()
    sx_ok = await check_searxng_reachable()
    sx_health = get_searxng_health()
    llm_ok = await llm_adapter.check_local_reachable()
    llm_snap = llm_adapter.status_snapshot(reachable=llm_ok)

    notes = []
    if not fc_ok:
        notes.append("Firecrawl (3002) is not reachable; using built-in robots.txt-compliant HTTP crawler.")
    if sx_ok and sx_health.get("state") == "rate_limited":
        notes.append(f"SearXNG (8080) is running, but {sx_health.get('detail') or 'upstream engines are temporarily rate-limited'}.")
    elif not sx_ok and not settings.serper_api_key:
        notes.append("SearXNG (8080) is offline; using official-site crawling (Firecrawl + HTTP + PDF).")
    if llm_snap["llm_state"] == "idle_unloaded":
        notes.append(
            f"Local Qwen LLM ({llm_snap['llm_model_file']}) is ready on-demand and currently unloaded to save VRAM/RAM. Auto-unloads after {llm_snap['llm_idle_unload_seconds']}s idle."
        )
    elif llm_snap["llm_state"] == "loaded":
        notes.append(
            f"Local Qwen LLM ({llm_snap['llm_model_file'] or settings.llm_model}) is loaded on port 8090."
        )
    elif not settings.openrouter_api_key:
        notes.append("No local instruct GGUF model found; using JSON-LD + deterministic heuristic extractor.")
    notes.append("Laptop mode: outbound TCP port 25 is typically blocked by ISPs — Axiom scores deliverability using Syntax, Disposable, Role, DNS/MX, Provider, SPF, and DMARC signals transparently.")

    return SystemStatusOut(
        database="sqlite" if settings.database_url.startswith("sqlite") else "postgresql",
        queue_mode=settings.queue_mode,
        crawler_default="firecrawl" if fc_ok else "http_robots_compliant",
        firecrawl_reachable=fc_ok,
        searxng_reachable=sx_ok,
        serper_configured=bool(settings.serper_api_key),
        llm_enabled=settings.llm_enabled,
        llm_local_reachable=llm_ok,
        llm_model=llm_snap["llm_model_file"] or settings.llm_model,
        openrouter_configured=bool(settings.openrouter_api_key),
        smtp_probe_enabled=settings.enable_smtp_probe,
        pattern_min_support=settings.pattern_min_support,
        notes=notes,
        extras={
            **llm_snap,
            "searxng_state": sx_health.get("state") if sx_ok else ("fallback_serper" if settings.serper_api_key else "offline"),
            "searxng_detail": sx_health.get("detail") or "",
            "search_cached_queries": sx_health.get("cached_queries", 0),
            "search_cache_ttl_hours": sx_health.get("ttl_hours", settings.search_cache_ttl_hours),
            "research_cache_ttl_hours": settings.cache_ttl_hours,
            "github_enrich_enabled": settings.github_enrich_enabled,
            "pdf_extraction_enabled": True,
            "pingutil_configured": is_pingutil_configured(),
            "pingutil_always_use": settings.pingutil_always_use,
            "max_pages_per_domain": settings.crawl_max_pages_per_domain,
            "respect_robots": settings.crawl_respect_robots,
            "allow_single_sample_inference": settings.allow_single_sample_inference,
            "allow_unconfirmed_dm_inference": settings.allow_unconfirmed_dm_inference,
            "ports": {
                "frontend": 3000,
                "firecrawl": 3002,
                "backend": 8000,
                "searxng": 8080,
                "local_llm": 8090,
            },
        },
    )


@app.post("/api/system/llm/unload")
def unload_local_llm():
    was_running = llm_adapter.unload_local()
    return {"unloaded": was_running, "status": "idle_unloaded"}


@app.patch("/api/system/settings")
def update_runtime_settings(payload: Dict[str, Any]):
    """Lightweight runtime toggle for optional verification behavior (never exposes secrets)."""
    if "pingutil_always_use" in payload:
        settings.pingutil_always_use = bool(payload["pingutil_always_use"])
    return {
        "pingutil_configured": is_pingutil_configured(),
        "pingutil_always_use": settings.pingutil_always_use,
    }


# --- Overview Dashboard Metrics ---


@app.get("/api/overview")
def overview(campaign_id: Optional[int] = None, db: Session = Depends(get_db)):
    campaign = _pick_campaign(db, campaign_id)
    total_companies = db.query(func.count(Company.id)).scalar() or 0
    complete_companies = db.query(func.count(Company.id)).filter(Company.research_status == "complete").scalar() or 0
    total_people = db.query(func.count(Person.id)).scalar() or 0
    total_sources = db.query(func.count(Source.id)).scalar() or 0
    total_claims = db.query(func.count(Claim.id)).scalar() or 0
    sourced_claims = db.query(func.count(Claim.id)).filter(Claim.source_id.is_not(None)).scalar() or 0

    disc_emails = db.query(func.count(Email.id)).filter(Email.classification == "discovered", Email.is_suppressed.is_(False)).scalar() or 0
    inf_emails = db.query(func.count(Email.id)).filter(Email.classification == "inferred", Email.is_suppressed.is_(False)).scalar() or 0
    suppressed_emails = db.query(func.count(Email.id)).filter(Email.is_suppressed.is_(True)).scalar() or 0
    personal_disc = db.query(func.count(Email.id)).filter(
        Email.classification == "discovered", Email.is_role_address.is_(False), Email.is_suppressed.is_(False)
    ).scalar() or 0
    role_disc = db.query(func.count(Email.id)).filter(
        Email.classification == "discovered", Email.is_role_address.is_(True), Email.is_suppressed.is_(False)
    ).scalar() or 0

    active_jobs = db.query(func.count(CrawlJob.id)).filter(CrawlJob.status.in_(["queued", "running"])).scalar() or 0
    failed_jobs = db.query(func.count(CrawlJob.id)).filter(CrawlJob.status == "failed").scalar() or 0

    critical_leads = 0
    high_leads = 0
    if campaign:
        critical_leads = db.query(func.count(QualificationScore.id)).filter(
            QualificationScore.campaign_id == campaign.id, QualificationScore.outreach_priority == "critical"
        ).scalar() or 0
        high_leads = db.query(func.count(QualificationScore.id)).filter(
            QualificationScore.campaign_id == campaign.id, QualificationScore.outreach_priority == "high"
        ).scalar() or 0

    recent_batches = db.query(Batch).order_by(desc(Batch.created_at)).limit(5).all()
    batch_items = []
    for b in recent_batches:
        done = db.query(func.count(CrawlJob.id)).filter(CrawlJob.batch_id == b.id, CrawlJob.status == "complete").scalar() or 0
        failed = db.query(func.count(CrawlJob.id)).filter(CrawlJob.batch_id == b.id, CrawlJob.status == "failed").scalar() or 0
        batch_items.append({
            "id": b.id,
            "name": b.name,
            "status": b.status,
            "source_filename": b.source_filename,
            "total_domains": b.total_domains,
            "completed_domains": done,
            "failed_domains": failed,
            "created_at": b.created_at.isoformat(),
        })

    evidence_coverage = round((sourced_claims / total_claims) * 100, 1) if total_claims else 0.0

    return {
        "active_campaign": {"id": campaign.id, "name": campaign.name} if campaign else None,
        "metrics": {
            "total_companies": total_companies,
            "complete_companies": complete_companies,
            "total_people": total_people,
            "discovered_emails": disc_emails,
            "personal_discovered_emails": personal_disc,
            "role_discovered_emails": role_disc,
            "inferred_emails": inf_emails,
            "suppressed_emails": suppressed_emails,
            "total_sources": total_sources,
            "total_claims": total_claims,
            "evidence_coverage_pct": evidence_coverage,
            "active_jobs": active_jobs,
            "failed_jobs": failed_jobs,
            "critical_leads": critical_leads,
            "high_leads": high_leads,
        },
        "recent_batches": batch_items,
    }


# --- Campaigns ---


@app.get("/api/campaigns", response_model=List[CampaignOut])
def list_campaigns(db: Session = Depends(get_db)):
    return db.query(Campaign).order_by(desc(Campaign.is_default), Campaign.id.asc()).all()


@app.post("/api/campaigns", response_model=CampaignOut)
def create_campaign(payload: CampaignCreate, db: Session = Depends(get_db)):
    if db.query(Campaign).filter(Campaign.name == payload.name).first():
        raise HTTPException(status_code=400, detail="Campaign name already exists")
    if payload.is_default:
        db.query(Campaign).update({Campaign.is_default: False})
    camp = Campaign(
        name=payload.name,
        description=payload.description,
        offer_summary=payload.offer_summary,
        target_industries=payload.target_industries,
        target_role_keywords=payload.target_role_keywords,
        target_departments=payload.target_departments,
        negative_role_keywords=payload.negative_role_keywords,
        weights_json=payload.weights.model_dump(),
        is_default=payload.is_default,
    )
    db.add(camp)
    db.commit()
    db.refresh(camp)
    recompute_campaign_scores(db, camp.id)
    return camp


@app.patch("/api/campaigns/{campaign_id}", response_model=CampaignOut)
def update_campaign(campaign_id: int, payload: CampaignUpdate, db: Session = Depends(get_db)):
    camp = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not camp:
        raise HTTPException(status_code=404, detail="Campaign not found")
    data = payload.model_dump(exclude_unset=True)
    if "weights" in data and data["weights"] is not None:
        camp.weights_json = data.pop("weights")
    if data.get("is_default"):
        db.query(Campaign).update({Campaign.is_default: False})
    for k, v in data.items():
        setattr(camp, k, v)
    db.commit()
    db.refresh(camp)
    recompute_campaign_scores(db, camp.id)
    return camp


@app.post("/api/campaigns/{campaign_id}/rerank")
def rerank_campaign(campaign_id: int, db: Session = Depends(get_db)):
    camp = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not camp:
        raise HTTPException(status_code=404, detail="Campaign not found")
    updated = recompute_campaign_scores(db, campaign_id)
    return {"campaign_id": campaign_id, "scores_updated": updated}


# --- Domain Import (JSON & CSV upload) ---


def _enqueue_domain_batch(
    db: Session,
    raw_domains: List[str],
    batch_name: str,
    source_filename: str,
    campaign_id: Optional[int],
    run_search: bool,
    background_tasks: BackgroundTasks,
) -> dict:
    cleaned: List[str] = []
    seen = set()
    invalid: List[str] = []
    for raw in raw_domains:
        d = normalize_domain(raw)
        if not d:
            if raw and raw.strip():
                invalid.append(raw.strip())
            continue
        if d not in seen:
            seen.add(d)
            cleaned.append(d)

    if not cleaned:
        raise HTTPException(status_code=400, detail="No valid company domains found in input.")

    campaign = _pick_campaign(db, campaign_id)
    batch = Batch(
        name=batch_name or "Domain Import",
        campaign_id=campaign.id if campaign else None,
        source_filename=source_filename,
        total_domains=len(cleaned),
        status="queued",
    )
    db.add(batch)
    db.flush()

    job_ids: List[int] = []
    for domain in cleaned:
        job = CrawlJob(
            batch_id=batch.id,
            campaign_id=campaign.id if campaign else None,
            input_domain=domain,
            status="queued",
            stage="queued",
        )
        db.add(job)
        db.flush()
        job_ids.append(job.id)
    db.commit()

    dispatch_mode = "background"
    for jid in job_ids:
        dispatch_mode = enqueue_job(jid, background_tasks=background_tasks, run_search_enrichment=run_search)

    return {
        "batch_id": batch.id,
        "batch_name": batch.name,
        "campaign_id": batch.campaign_id,
        "queued_domains": cleaned,
        "invalid_entries": invalid[:25],
        "job_ids": job_ids,
        "dispatch_mode": dispatch_mode,
    }


@app.post("/api/imports/domains")
def import_domains_json(
    payload: ImportDomainsRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    return _enqueue_domain_batch(
        db=db,
        raw_domains=payload.domains,
        batch_name=payload.batch_name,
        source_filename="manual-input",
        campaign_id=payload.campaign_id,
        run_search=payload.run_search,
        background_tasks=background_tasks,
    )


@app.post("/api/imports/csv")
async def import_domains_csv(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    batch_name: str = Form("CSV Upload"),
    campaign_id: Optional[int] = Form(None),
    run_search: bool = Form(False),
    db: Session = Depends(get_db),
):
    raw_bytes = await file.read()
    text = raw_bytes.decode("utf-8-sig", errors="ignore")
    raw_domains: List[str] = []

    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if rows:
        header = [h.strip().lower() for h in rows[0]]
        domain_col = -1
        for idx, h in enumerate(header):
            if any(k in h for k in ("domain", "website", "url", "site")):
                domain_col = idx
                break
        if domain_col >= 0:
            for row in rows[1:]:
                if domain_col < len(row) and row[domain_col].strip():
                    raw_domains.append(row[domain_col])
        else:
            # Treat first column of every row as candidate domain
            for row in rows:
                if row and row[0].strip():
                    raw_domains.append(row[0])

    return _enqueue_domain_batch(
        db=db,
        raw_domains=raw_domains,
        batch_name=batch_name or (file.filename or "CSV Upload"),
        source_filename=file.filename or "upload.csv",
        campaign_id=campaign_id,
        run_search=run_search,
        background_tasks=background_tasks,
    )


# --- Decision-Makers ---


@app.get("/api/decision-makers")
def list_decision_makers(
    campaign_id: Optional[int] = None,
    search: str = "",
    email_type: str = "",  # discovered|inferred|unknown|suppressed
    verification_status: str = "",
    department: str = "",
    priority: str = "",
    min_score: float = 0.0,
    limit: int = Query(150, le=500),
    db: Session = Depends(get_db),
):
    campaign = _pick_campaign(db, campaign_id)
    if not campaign:
        return {"campaign": None, "items": [], "total": 0}

    rows = (
        db.query(QualificationScore, Person, Company, EmploymentHistory)
        .join(Person, Person.id == QualificationScore.person_id)
        .join(Company, Company.id == QualificationScore.company_id)
        .join(
            EmploymentHistory,
            (EmploymentHistory.person_id == Person.id)
            & (EmploymentHistory.company_id == Company.id)
            & (EmploymentHistory.is_current.is_(True)),
        )
        .filter(QualificationScore.campaign_id == campaign.id)
        .order_by(desc(QualificationScore.overall_score), desc(QualificationScore.service_relevance_score))
        .all()
    )

    items = []
    seen_pairs = set()
    search_l = search.strip().lower()

    for qs, person, company, emp in rows:
        pair_key = (person.id, company.id)
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        p_emails = db.query(Email).filter(Email.company_id == company.id, Email.person_id == person.id).all()
        best = _best_person_email(p_emails)
        e_type = "suppressed" if (best and best.is_suppressed) else (best.classification if best else "unknown")
        v_status = best.verification_status if best else "not_checked"

        if email_type and e_type != email_type:
            continue
        if verification_status and v_status != verification_status:
            continue
        if department and emp.department.lower() != department.lower():
            continue
        if priority and qs.outreach_priority.lower() != priority.lower():
            continue
        if qs.overall_score < min_score:
            continue
        if search_l:
            haystack = " ".join([
                person.full_name,
                emp.title,
                emp.department,
                company.name,
                company.canonical_domain,
                best.address if best else "",
            ]).lower()
            if search_l not in haystack:
                continue

        source_obj = db.query(Source).filter(Source.id == emp.source_id).first() if emp.source_id else None
        email_source_obj = db.query(Source).filter(Source.id == best.source_id).first() if (best and best.source_id) else None
        source_urls = list(dict.fromkeys([u for u in [source_obj.url if source_obj else None, email_source_obj.url if email_source_obj else None] if u]))

        items.append({
            "person_id": person.id,
            "company_id": company.id,
            "company_name": company.name,
            "canonical_domain": company.canonical_domain,
            "full_name": person.full_name,
            "title": emp.title,
            "department": emp.department,
            "seniority": emp.seniority,
            "email_id": best.id if best else None,
            "email": best.address if best else None,
            "email_type": e_type,
            "is_role_address": best.is_role_address if best else False,
            "pattern_used": best.pattern_used if best else "",
            "verification_status": v_status,
            "authority_score": qs.authority_score,
            "service_relevance_score": qs.service_relevance_score,
            "company_fit_score": qs.company_fit_score,
            "evidence_score": qs.evidence_score,
            "contact_confidence_score": qs.contact_confidence_score,
            "overall_score": qs.overall_score,
            "outreach_priority": qs.outreach_priority,
            "rationale": qs.rationale,
            "source_urls": source_urls,
            "evidence_excerpt": emp.evidence_excerpt,
            "profile_urls": person.profile_urls_json or {},
            "last_checked": (best.last_checked_at.isoformat() if (best and best.last_checked_at) else emp.observed_at.isoformat()),
        })

    return {
        "campaign": {"id": campaign.id, "name": campaign.name, "weights_json": campaign.weights_json},
        "total": len(items),
        "items": items[:limit],
    }


@app.get("/api/people/{person_id}/evidence")
def person_evidence(person_id: int, campaign_id: Optional[int] = None, db: Session = Depends(get_db)):
    person = db.query(Person).filter(Person.id == person_id).first()
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")

    campaign = _pick_campaign(db, campaign_id)
    emps = db.query(EmploymentHistory).filter(EmploymentHistory.person_id == person.id).all()
    emp_data = []
    company = None
    for emp in emps:
        c = db.query(Company).filter(Company.id == emp.company_id).first()
        if c and not company:
            company = c
        src = db.query(Source).filter(Source.id == emp.source_id).first() if emp.source_id else None
        emp_data.append({
            "title": emp.title,
            "department": emp.department,
            "seniority": emp.seniority,
            "is_current": emp.is_current,
            "company_name": c.name if c else "",
            "company_domain": c.canonical_domain if c else "",
            "confidence": emp.confidence,
            "excerpt": emp.evidence_excerpt,
            "observed_at": emp.observed_at.isoformat(),
            "source": {
                "url": src.url,
                "page_title": src.page_title,
                "crawl_provider": src.crawl_provider,
                "retrieved_at": src.retrieved_at.isoformat(),
            } if src else None,
        })

    emails = db.query(Email).filter(Email.person_id == person.id).all()
    email_data = []
    for em in emails:
        src = db.query(Source).filter(Source.id == em.source_id).first() if em.source_id else None
        verifs = [
            {
                "syntax_ok": v.syntax_ok,
                "dns_ok": v.dns_ok,
                "mx_ok": v.mx_ok,
                "mx_records": v.mx_records_json,
                "mail_provider": v.mail_provider,
                "is_disposable": v.is_disposable,
                "is_role_address": v.is_role_address,
                "smtp_status": v.smtp_status,
                "catch_all_status": v.catch_all_status,
                "external_status": v.external_status,
                "final_status": v.final_status,
                "provider": v.provider,
                "raw_result": v.raw_result_json,
                "checked_at": v.checked_at.isoformat(),
            }
            for v in em.verifications[:5]
        ]
        email_data.append({
            "id": em.id,
            "address": em.address,
            "classification": "suppressed" if em.is_suppressed else em.classification,
            "pattern_used": em.pattern_used,
            "pattern_support_count": em.pattern_support_count,
            "is_role_address": em.is_role_address,
            "is_suppressed": em.is_suppressed,
            "suppression_reason": em.suppression_reason,
            "verification_status": em.verification_status,
            "contact_confidence": em.contact_confidence,
            "association_note": em.association_note,
            "first_seen_at": em.first_seen_at.isoformat(),
            "last_checked_at": em.last_checked_at.isoformat() if em.last_checked_at else None,
            "source_url": src.url if src else None,
            "verifications": verifs,
        })

    claims = db.query(Claim).filter(Claim.subject_type == "person", Claim.subject_id == person.id).order_by(desc(Claim.observed_at)).all()
    claim_data = []
    for cl in claims:
        src = db.query(Source).filter(Source.id == cl.source_id).first() if cl.source_id else None
        claim_data.append({
            "claim_type": cl.claim_type,
            "claim_value": cl.claim_value,
            "excerpt": cl.excerpt,
            "extraction_method": cl.extraction_method,
            "confidence": cl.confidence,
            "source_url": src.url if src else None,
            "observed_at": cl.observed_at.isoformat(),
        })

    score_obj = None
    if campaign and company:
        qs = db.query(QualificationScore).filter(
            QualificationScore.campaign_id == campaign.id,
            QualificationScore.person_id == person.id,
            QualificationScore.company_id == company.id,
        ).first()
        if qs:
            score_obj = {
                "campaign_name": campaign.name,
                "overall_score": qs.overall_score,
                "outreach_priority": qs.outreach_priority,
                "rationale": qs.rationale,
                "breakdown": qs.score_breakdown_json,
                "calculated_at": qs.calculated_at.isoformat(),
            }

    return {
        "person": {
            "id": person.id,
            "full_name": person.full_name,
            "profile_urls": person.profile_urls_json or {},
            "identity_confidence": person.identity_confidence,
        },
        "company": {
            "id": company.id,
            "name": company.name,
            "canonical_domain": company.canonical_domain,
            "industry": company.industry,
            "summary": company.company_summary,
        } if company else None,
        "employments": emp_data,
        "emails": email_data,
        "claims": claim_data,
        "score": score_obj,
    }


# --- Companies ---


@app.get("/api/companies")
def list_companies(
    campaign_id: Optional[int] = None,
    search: str = "",
    status: str = "",
    db: Session = Depends(get_db),
):
    campaign = _pick_campaign(db, campaign_id)
    q = db.query(Company).order_by(desc(Company.updated_at))
    if status:
        q = q.filter(Company.research_status == status)
    companies = q.all()
    search_l = search.strip().lower()

    items = []
    for c in companies:
        if search_l and search_l not in (c.name + " " + c.canonical_domain + " " + (c.industry or "")).lower():
            continue
        people_cnt = db.query(func.count(EmploymentHistory.id)).filter(EmploymentHistory.company_id == c.id).scalar() or 0
        disc_cnt = db.query(func.count(Email.id)).filter(Email.company_id == c.id, Email.classification == "discovered").scalar() or 0
        inf_cnt = db.query(func.count(Email.id)).filter(Email.company_id == c.id, Email.classification == "inferred").scalar() or 0
        src_cnt = db.query(func.count(Source.id)).filter(Source.company_id == c.id).scalar() or 0
        top_fit = None
        if campaign:
            qs = db.query(QualificationScore).filter(
                QualificationScore.campaign_id == campaign.id, QualificationScore.company_id == c.id
            ).first()
            if qs:
                top_fit = qs.company_fit_score
        top_pat = db.query(EmailPattern).filter(EmailPattern.company_id == c.id).order_by(desc(EmailPattern.support_count)).first()

        items.append({
            "id": c.id,
            "name": c.name,
            "canonical_domain": c.canonical_domain,
            "website_url": c.website_url,
            "industry": c.industry,
            "business_model": c.business_model,
            "location": c.location,
            "company_fit_score": top_fit,
            "summary": c.company_summary,
            "research_status": c.research_status,
            "social_links": c.social_links_json or {},
            "tech_signals": c.tech_signals_json or [],
            "people_count": people_cnt,
            "discovered_emails": disc_cnt,
            "inferred_emails": inf_cnt,
            "sources_count": src_cnt,
            "learned_pattern": f"{top_pat.pattern} ({top_pat.support_count}/{top_pat.total_samples})" if top_pat else None,
            "last_researched_at": c.last_researched_at.isoformat() if c.last_researched_at else None,
        })
    return {"items": items, "total": len(items)}


@app.get("/api/companies/{company_id}")
def get_company_detail(company_id: int, db: Session = Depends(get_db)):
    c = db.query(Company).filter(Company.id == company_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Company not found")

    domains = [
        {"input_domain": d.input_domain, "domain": d.domain, "relationship_type": d.relationship_type, "resolved_url": d.resolved_url}
        for d in c.domains
    ]
    sources = [
        {
            "id": s.id,
            "url": s.url,
            "source_type": s.source_type,
            "page_title": s.page_title,
            "crawl_provider": s.crawl_provider,
            "http_status": s.http_status,
            "excerpt": s.excerpt,
            "retrieved_at": s.retrieved_at.isoformat(),
        }
        for s in db.query(Source).filter(Source.company_id == c.id).order_by(Source.id.asc()).all()
    ]
    emails = [
        {
            "id": e.id,
            "address": e.address,
            "classification": "suppressed" if e.is_suppressed else e.classification,
            "is_role_address": e.is_role_address,
            "pattern_used": e.pattern_used,
            "verification_status": e.verification_status,
            "contact_confidence": e.contact_confidence,
            "person_id": e.person_id,
            "association_note": e.association_note,
        }
        for e in db.query(Email).filter(Email.company_id == c.id).all()
    ]
    patterns = [
        {
            "domain": p.domain,
            "pattern": p.pattern,
            "support_count": p.support_count,
            "total_samples": p.total_samples,
            "consistency_score": p.consistency_score,
            "sample_emails": p.sample_emails_json,
            "exceptions": p.exceptions_json,
        }
        for p in c.patterns
    ]
    signals = [
        {"signal_type": s.signal_type, "label": s.label, "summary": s.summary, "observed_at": s.observed_at.isoformat()}
        for s in c.signals
    ]
    people = []
    for emp in db.query(EmploymentHistory).filter(EmploymentHistory.company_id == c.id).all():
        p = db.query(Person).filter(Person.id == emp.person_id).first()
        if not p:
            continue
        people.append({
            "person_id": p.id,
            "full_name": p.full_name,
            "title": emp.title,
            "department": emp.department,
            "seniority": emp.seniority,
            "confidence": emp.confidence,
            "excerpt": emp.evidence_excerpt,
        })

    return {
        "company": {
            "id": c.id,
            "name": c.name,
            "canonical_domain": c.canonical_domain,
            "website_url": c.website_url,
            "industry": c.industry,
            "business_model": c.business_model,
            "location": c.location,
            "size_indicator": c.size_indicator,
            "summary": c.company_summary,
            "description": c.description,
            "services": c.services_json or [],
            "social_links": c.social_links_json or {},
            "tech_signals": c.tech_signals_json or [],
            "research_status": c.research_status,
            "last_researched_at": c.last_researched_at.isoformat() if c.last_researched_at else None,
        },
        "domains": domains,
        "patterns": patterns,
        "signals": signals,
        "people": people,
        "emails": emails,
        "sources": sources,
    }


# --- Verification & Suppression ---


@app.post("/api/emails/{email_id}/verify")
async def reverify_email(email_id: int, db: Session = Depends(get_db)):
    em = db.query(Email).filter(Email.id == email_id).first()
    if not em:
        raise HTTPException(status_code=404, detail="Email not found")
    vr = await verify_email(em.address, em.classification)
    em.verification_status = vr.final_status
    em.contact_confidence = vr.contact_confidence
    em.last_checked_at = datetime.now(timezone.utc)
    db.add(
        EmailVerification(
            email_id=em.id,
            syntax_ok=vr.syntax_ok,
            dns_ok=vr.dns_ok,
            mx_ok=vr.mx_ok,
            mx_records_json=vr.mx_records,
            mail_provider=vr.mail_provider,
            is_disposable=vr.is_disposable,
            is_role_address=vr.is_role_address,
            smtp_status=vr.smtp_status,
            catch_all_status=vr.catch_all_status,
            external_status=vr.external_status,
            final_status=vr.final_status,
            provider=vr.provider,
            raw_result_json=vr.raw_result,
        )
    )
    db.commit()
    for camp in db.query(Campaign).all():
        recompute_campaign_scores(db, camp.id)
    return {
        "email_id": em.id,
        "address": em.address,
        "final_status": vr.final_status,
        "contact_confidence": vr.contact_confidence,
        "mail_provider": vr.mail_provider,
        "mx_ok": vr.mx_ok,
        "smtp_status": vr.smtp_status,
        "catch_all_status": vr.catch_all_status,
        "external_status": vr.external_status,
        "verification_source": vr.provider,
        "pingutil": (vr.raw_result or {}).get("pingutil"),
        "limitation": (vr.raw_result or {}).get("limitation", ""),
    }


@app.get("/api/suppressions")
def list_suppressions(db: Session = Depends(get_db)):
    rows = db.query(SuppressionRecord).order_by(desc(SuppressionRecord.created_at)).all()
    return {
        "items": [
            {
                "id": r.id,
                "email": r.email,
                "domain": r.domain,
                "reason": r.reason,
                "suppressed_by": r.suppressed_by,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@app.post("/api/suppressions")
def add_suppression(payload: SuppressionCreate, db: Session = Depends(get_db)):
    email_val = payload.email.strip().lower() if payload.email else None
    domain_val = normalize_domain(payload.domain) if payload.domain else None
    if not email_val and not domain_val:
        raise HTTPException(status_code=400, detail="Provide either an email or a domain to suppress.")

    existing = None
    if email_val:
        existing = db.query(SuppressionRecord).filter(SuppressionRecord.email == email_val).first()
    if not existing:
        rec = SuppressionRecord(email=email_val, domain=domain_val, reason=payload.reason)
        db.add(rec)
    if email_val:
        db.query(Email).filter(Email.address == email_val).update({
            Email.is_suppressed: True,
            Email.classification: "suppressed",
            Email.suppression_reason: payload.reason,
            Email.contact_confidence: 0.0,
        })
    if domain_val:
        db.query(Email).filter(Email.domain == domain_val).update({
            Email.is_suppressed: True,
            Email.classification: "suppressed",
            Email.suppression_reason: payload.reason,
            Email.contact_confidence: 0.0,
        })
    db.commit()
    return {"status": "suppressed", "email": email_val, "domain": domain_val}


# --- Jobs & Retries ---


@app.get("/api/jobs")
def list_jobs(limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    jobs = db.query(CrawlJob).order_by(desc(CrawlJob.created_at)).limit(limit).all()
    return {
        "items": [
            {
                "id": j.id,
                "batch_id": j.batch_id,
                "company_id": j.company_id,
                "input_domain": j.input_domain,
                "status": j.status,
                "stage": j.stage,
                "provider": j.provider,
                "pages_crawled": j.pages_crawled,
                "people_found": j.people_found,
                "emails_discovered": j.emails_discovered,
                "emails_inferred": j.emails_inferred,
                "retry_count": j.retry_count,
                "error_message": j.error_message,
                "logs": j.log_json or [],
                "duration_ms": j.duration_ms,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "finished_at": j.finished_at.isoformat() if j.finished_at else None,
                "created_at": j.created_at.isoformat(),
            }
            for j in jobs
        ]
    }


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    job = db.query(CrawlJob).filter(CrawlJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.status = "queued"
    job.stage = "queued"
    job.error_message = ""
    job.retry_count += 1
    db.commit()
    mode = enqueue_job(job.id, background_tasks=background_tasks)
    return {"job_id": job.id, "status": "queued", "dispatch_mode": mode}


# --- CSV Exports (Section 15.1 & 15.2 of Project Brief) ---


@app.get("/api/exports/companies.csv")
def export_companies_csv(campaign_id: Optional[int] = None, db: Session = Depends(get_db)):
    campaign = _pick_campaign(db, campaign_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Input domain",
        "Canonical domain",
        "Company name",
        "Industry / business type",
        "Location",
        "Company fit score",
        "Company summary",
        "Website / social links",
        "Tech signals",
        "Learned email pattern",
        "Research status",
        "Last researched",
    ])
    for c in db.query(Company).order_by(Company.canonical_domain.asc()).all():
        cd = db.query(CompanyDomain).filter(CompanyDomain.company_id == c.id).first()
        fit = ""
        if campaign:
            qs = db.query(QualificationScore).filter(
                QualificationScore.campaign_id == campaign.id, QualificationScore.company_id == c.id
            ).first()
            if qs:
                fit = qs.company_fit_score
        pat = db.query(EmailPattern).filter(EmailPattern.company_id == c.id).order_by(desc(EmailPattern.support_count)).first()
        links = [c.website_url] + list((c.social_links_json or {}).values())
        writer.writerow([
            cd.input_domain if cd else c.canonical_domain,
            c.canonical_domain,
            c.name,
            f"{c.industry} / {c.business_model}",
            c.location,
            fit,
            c.company_summary,
            " | ".join([l for l in links if l]),
            ", ".join(c.tech_signals_json or []),
            f"{pat.pattern} ({pat.support_count}/{pat.total_samples})" if pat else "",
            c.research_status,
            c.last_researched_at.isoformat() if c.last_researched_at else "",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="companies.csv"'},
    )


@app.get("/api/exports/decision-makers.csv")
def export_decision_makers_csv(
    campaign_id: Optional[int] = None,
    min_score: float = 0.0,
    include_suppressed: bool = False,
    db: Session = Depends(get_db),
):
    campaign = _pick_campaign(db, campaign_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Company",
        "Domain",
        "Person",
        "Current title",
        "Department",
        "Email",
        "Email type",
        "Verification status",
        "Authority score",
        "Service relevance score",
        "Company fit score",
        "Evidence score",
        "Contact confidence",
        "Overall score",
        "Source URLs",
        "Last checked",
        "Selection rationale",
        "Outreach priority",
    ])
    if campaign:
        rows = (
            db.query(QualificationScore, Person, Company, EmploymentHistory)
            .join(Person, Person.id == QualificationScore.person_id)
            .join(Company, Company.id == QualificationScore.company_id)
            .join(
                EmploymentHistory,
                (EmploymentHistory.person_id == Person.id)
                & (EmploymentHistory.company_id == Company.id)
                & (EmploymentHistory.is_current.is_(True)),
            )
            .filter(QualificationScore.campaign_id == campaign.id, QualificationScore.overall_score >= min_score)
            .order_by(desc(QualificationScore.overall_score))
            .all()
        )
        seen = set()
        for qs, person, company, emp in rows:
            if (person.id, company.id) in seen:
                continue
            seen.add((person.id, company.id))
            p_emails = db.query(Email).filter(Email.company_id == company.id, Email.person_id == person.id).all()
            best = _best_person_email(p_emails)
            if best and best.is_suppressed and not include_suppressed:
                continue
            e_type = "Suppressed" if (best and best.is_suppressed) else (best.classification.title() if best else "Unknown")
            src = db.query(Source).filter(Source.id == emp.source_id).first() if emp.source_id else None
            esrc = db.query(Source).filter(Source.id == best.source_id).first() if (best and best.source_id) else None
            urls = list(dict.fromkeys([u for u in [src.url if src else None, esrc.url if esrc else None] if u]))
            writer.writerow([
                company.name,
                company.canonical_domain,
                person.full_name,
                emp.title,
                emp.department,
                best.address if best else "",
                e_type,
                best.verification_status if best else "not_checked",
                qs.authority_score,
                qs.service_relevance_score,
                qs.company_fit_score,
                qs.evidence_score,
                qs.contact_confidence_score,
                qs.overall_score,
                " | ".join(urls),
                (best.last_checked_at.isoformat() if (best and best.last_checked_at) else emp.observed_at.isoformat()),
                qs.rationale,
                qs.outreach_priority,
            ])

    buf.seek(0)
    filename = "decision_makers.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
