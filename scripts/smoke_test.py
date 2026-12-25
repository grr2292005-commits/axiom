import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.database import SessionLocal, init_db
from app.models import Campaign, Company, CrawlJob, Email, Person, QualificationScore, Source, EmploymentHistory
from app.seed import seed_default_campaigns
from app.services.pipeline import _process_job_async


async def main():
    init_db()
    db = SessionLocal()
    seed_default_campaigns(db)
    camp = db.query(Campaign).filter(Campaign.is_default.is_(True)).first()

    domains = ["posthog.com", "cal.com", "linear.app"]
    for d in domains:
        job = CrawlJob(input_domain=d, campaign_id=camp.id, status="queued", stage="queued")
        db.add(job)
        db.commit()
        db.refresh(job)
        await _process_job_async(job.id, run_search_enrichment=False)
        db.refresh(job)
        print(
            f"JOB {d}: status={job.status} provider={job.provider} pages={job.pages_crawled} "
            f"people={job.people_found} disc={job.emails_discovered} inf={job.emails_inferred} "
            f"ms={job.duration_ms} err={job.error_message}"
        )
        for line in (job.log_json or [])[:6]:
            print("   ", line)

    print("\n--- COMPANIES ---")
    for c in db.query(Company).all():
        print(
            f"  {c.canonical_domain} | {c.name} | {c.industry} | {c.business_model} "
            f"| tech={c.tech_signals_json[:5]} | status={c.research_status}"
        )

    print("\n--- TOP 15 SCORED DECISION-MAKERS ---")
    rows = (
        db.query(QualificationScore, Person, Company, EmploymentHistory)
        .join(Person, Person.id == QualificationScore.person_id)
        .join(Company, Company.id == QualificationScore.company_id)
        .join(
            EmploymentHistory,
            (EmploymentHistory.person_id == Person.id)
            & (EmploymentHistory.company_id == Company.id),
        )
        .filter(QualificationScore.campaign_id == camp.id)
        .order_by(QualificationScore.overall_score.desc())
        .limit(15)
        .all()
    )
    for qs, p, c, emp in rows:
        em = db.query(Email).filter(Email.person_id == p.id, Email.company_id == c.id).first()
        em_str = f"{em.address} ({em.classification}/{em.verification_status})" if em else "none (unknown)"
        print(
            f"  {qs.overall_score:5.1f} [{qs.outreach_priority:8s}] {p.full_name} — {emp.title} @ {c.canonical_domain} "
            f"| A={qs.authority_score:.0f} R={qs.service_relevance_score:.0f} F={qs.company_fit_score:.0f} "
            f"E={qs.evidence_score:.0f} C={qs.contact_confidence_score:.0f} | email={em_str}"
        )

    print("\n--- DISCOVERED / INFERRED EMAILS SAMPLE ---")
    for e in db.query(Email).limit(20).all():
        print(
            f"  {e.address} | {e.classification} | role={e.is_role_address} "
            f"| verif={e.verification_status} | conf={e.contact_confidence}"
        )

    print(f"\nTotal sources: {db.query(Source).count()}")
    db.close()


if __name__ == "__main__":
    asyncio.run(main())
