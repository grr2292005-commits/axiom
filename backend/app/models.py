from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    offer_summary: Mapped[str] = mapped_column(Text, default="")
    target_industries: Mapped[list] = mapped_column(JSON, default=list)
    target_role_keywords: Mapped[list] = mapped_column(JSON, default=list)
    target_departments: Mapped[list] = mapped_column(JSON, default=list)
    negative_role_keywords: Mapped[list] = mapped_column(JSON, default=list)
    # Default weights per project brief section 11.3
    weights_json: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "authority": 0.25,
            "service_relevance": 0.30,
            "company_fit": 0.20,
            "evidence_quality": 0.15,
            "contact_confidence": 0.10,
        },
    )
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Batch(Base):
    __tablename__ = "batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    source_filename: Mapped[str] = mapped_column(String(255), default="manual-paste")
    total_domains: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(40), default="queued")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    jobs: Mapped[list["CrawlJob"]] = relationship(back_populates="batch")


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    canonical_domain: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    company_summary: Mapped[str] = mapped_column(Text, default="")
    industry: Mapped[str] = mapped_column(String(160), default="Unknown")
    business_model: Mapped[str] = mapped_column(String(120), default="Unknown")
    location: Mapped[str] = mapped_column(String(200), default="")
    size_indicator: Mapped[str] = mapped_column(String(80), default="")
    services_json: Mapped[list] = mapped_column(JSON, default=list)
    website_url: Mapped[str] = mapped_column(String(500), default="")
    social_links_json: Mapped[dict] = mapped_column(JSON, default=dict)
    tech_signals_json: Mapped[list] = mapped_column(JSON, default=list)
    research_status: Mapped[str] = mapped_column(String(40), default="queued")  # queued|processing|complete|needs_review|failed
    last_researched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    domains: Mapped[list["CompanyDomain"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    employments: Mapped[list["EmploymentHistory"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    emails: Mapped[list["Email"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    signals: Mapped[list["CompanySignal"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    patterns: Mapped[list["EmailPattern"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    sources: Mapped[list["Source"]] = relationship(back_populates="company", cascade="all, delete-orphan")


class CompanyDomain(Base):
    __tablename__ = "company_domains"
    __table_args__ = (UniqueConstraint("company_id", "domain", name="uq_company_domain"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    input_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    relationship_type: Mapped[str] = mapped_column(String(60), default="primary")  # primary|redirect|alias
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    resolved_url: Mapped[str] = mapped_column(String(500), default="")
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped["Company"] = relationship(back_populates="domains")


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_type: Mapped[str] = mapped_column(String(60), default="company_page")  # company_page|search_result|sitemap|document|metadata
    publisher_domain: Mapped[str] = mapped_column(String(255), default="")
    page_title: Mapped[str] = mapped_column(String(400), default="")
    crawl_provider: Mapped[str] = mapped_column(String(60), default="http")  # firecrawl|http|searxng|serper
    http_status: Mapped[int | None] = mapped_column(Integer)
    excerpt: Mapped[str] = mapped_column(Text, default="")
    robots_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    permitted_use_note: Mapped[str] = mapped_column(String(255), default="Publicly accessible web page")
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped["Company | None"] = relationship(back_populates="sources")


class Person(Base):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), default="")
    last_name: Mapped[str] = mapped_column(String(100), default="")
    normalized_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    profile_urls_json: Mapped[dict] = mapped_column(JSON, default=dict)
    identity_confidence: Mapped[float] = mapped_column(Float, default=0.7)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    employments: Mapped[list["EmploymentHistory"]] = relationship(back_populates="person", cascade="all, delete-orphan")
    emails: Mapped[list["Email"]] = relationship(back_populates="person")


class EmploymentHistory(Base):
    __tablename__ = "employment_history"
    __table_args__ = (UniqueConstraint("person_id", "company_id", "title", name="uq_person_company_title"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(240), default="Unknown Role")
    department: Mapped[str] = mapped_column(String(120), default="Other")
    seniority: Mapped[str] = mapped_column(String(60), default="unknown")  # executive|department_head|manager|specialist|unknown
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    evidence_excerpt: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.7)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped["Person"] = relationship(back_populates="employments")
    company: Mapped["Company"] = relationship(back_populates="employments")


class EmailPattern(Base):
    __tablename__ = "email_patterns"
    __table_args__ = (UniqueConstraint("company_id", "domain", "pattern", name="uq_company_domain_pattern"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(255), nullable=False)
    pattern: Mapped[str] = mapped_column(String(80), nullable=False)  # first.last | first | flast | first_last | last
    support_count: Mapped[int] = mapped_column(Integer, default=0)
    total_samples: Mapped[int] = mapped_column(Integer, default=0)
    consistency_score: Mapped[float] = mapped_column(Float, default=0.0)
    sample_emails_json: Mapped[list] = mapped_column(JSON, default=list)
    exceptions_json: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    company: Mapped["Company"] = relationship(back_populates="patterns")


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = (UniqueConstraint("address", "company_id", name="uq_email_company"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    address: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"), index=True)
    # Honest classifications: discovered | inferred | unknown | suppressed
    classification: Mapped[str] = mapped_column(String(40), nullable=False, default="discovered")
    pattern_used: Mapped[str] = mapped_column(String(80), default="")
    pattern_support_count: Mapped[int] = mapped_column(Integer, default=0)
    is_role_address: Mapped[bool] = mapped_column(Boolean, default=False)
    is_suppressed: Mapped[bool] = mapped_column(Boolean, default=False)
    suppression_reason: Mapped[str] = mapped_column(String(255), default="")
    # Verification summary (latest check; full history is in email_verifications)
    verification_status: Mapped[str] = mapped_column(String(40), default="not_checked")  # valid_looking|invalid|risky|catch_all|unknown|not_checked
    contact_confidence: Mapped[float] = mapped_column(Float, default=0.0)  # 0..100
    association_note: Mapped[str] = mapped_column(String(300), default="")
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    company: Mapped["Company"] = relationship(back_populates="emails")
    person: Mapped["Person | None"] = relationship(back_populates="emails")
    verifications: Mapped[list["EmailVerification"]] = relationship(
        back_populates="email", cascade="all, delete-orphan", order_by="EmailVerification.checked_at.desc()"
    )


class EmailVerification(Base):
    __tablename__ = "email_verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    syntax_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    dns_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    mx_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    mx_records_json: Mapped[list] = mapped_column(JSON, default=list)
    mail_provider: Mapped[str] = mapped_column(String(100), default="")
    is_disposable: Mapped[bool] = mapped_column(Boolean, default=False)
    is_role_address: Mapped[bool] = mapped_column(Boolean, default=False)
    smtp_status: Mapped[str] = mapped_column(String(60), default="skipped")  # accepted|rejected|greylisted|blocked|skipped|error
    catch_all_status: Mapped[str] = mapped_column(String(40), default="not_checked")  # yes|no|unknown|not_checked
    external_status: Mapped[str] = mapped_column(String(60), default="")
    final_status: Mapped[str] = mapped_column(String(40), nullable=False)  # valid_looking|invalid|risky|catch_all|unknown
    provider: Mapped[str] = mapped_column(String(60), default="internal_dns_v1")
    raw_result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    email: Mapped["Email"] = relationship(back_populates="verifications")


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (Index("ix_claims_subject", "subject_type", "subject_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject_type: Mapped[str] = mapped_column(String(40), nullable=False)  # company|person|email
    subject_id: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(80), nullable=False)  # title|name|email|company_desc|industry|location|email_pattern|signal
    claim_value: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="")
    extraction_method: Mapped[str] = mapped_column(String(60), default="heuristic")  # llm_local|llm_openrouter|heuristic|regex|json_ld|mailto|pattern_inference
    confidence: Mapped[float] = mapped_column(Float, default=0.7)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CompanySignal(Base):
    __tablename__ = "company_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    signal_type: Mapped[str] = mapped_column(String(80), nullable=False)  # tech_stack|hiring|content|podcast|launch|social
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped["Company"] = relationship(back_populates="signals")


class QualificationScore(Base):
    __tablename__ = "qualification_scores"
    __table_args__ = (UniqueConstraint("campaign_id", "person_id", "company_id", name="uq_campaign_person_company"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    company_fit_score: Mapped[float] = mapped_column(Float, default=0.0)
    authority_score: Mapped[float] = mapped_column(Float, default=0.0)
    service_relevance_score: Mapped[float] = mapped_column(Float, default=0.0)
    evidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    contact_confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    overall_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    outreach_priority: Mapped[str] = mapped_column(String(30), default="medium")  # critical|high|medium|low
    rationale: Mapped[str] = mapped_column(Text, default="")
    score_breakdown_json: Mapped[dict] = mapped_column(JSON, default=dict)
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CrawlJob(Base):
    __tablename__ = "crawl_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id", ondelete="SET NULL"), index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    input_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)  # queued|running|complete|partial|failed
    stage: Mapped[str] = mapped_column(String(80), default="queued")
    provider: Mapped[str] = mapped_column(String(60), default="auto")
    pages_crawled: Mapped[int] = mapped_column(Integer, default=0)
    people_found: Mapped[int] = mapped_column(Integer, default=0)
    emails_discovered: Mapped[int] = mapped_column(Integer, default=0)
    emails_inferred: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")
    log_json: Mapped[list] = mapped_column(JSON, default=list)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    batch: Mapped["Batch | None"] = relationship(back_populates="jobs")


class SuppressionRecord(Base):
    __tablename__ = "suppression_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str | None] = mapped_column(String(320), unique=True, index=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    reason: Mapped[str] = mapped_column(String(255), default="manual_suppression")
    suppressed_by: Mapped[str] = mapped_column(String(100), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
