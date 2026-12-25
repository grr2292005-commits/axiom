from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.adapters.crawler import crawl_specific_urls, extract_emails_from_pdfs, get_crawler_provider
from app.adapters.github_enrich import enrich_from_public_github
from app.adapters.domain_utils import (
    detect_email_pattern,
    extract_domain_from_url,
    generate_email_from_pattern,
    infer_department_and_seniority,
    is_role_address,
    normalize_domain,
    normalize_person_name,
    split_person_name,
)
from app.adapters.search import run_search_with_status
from app.adapters.verifier import verify_email
from app.config import settings
from app.database import SessionLocal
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
from app.services.extractor import extract_company_and_people
from app.services.scoring import score_person_for_campaign


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_suppressed(db: Session, email: Optional[str] = None, domain: Optional[str] = None) -> tuple[bool, str]:
    if email:
        rec = db.query(SuppressionRecord).filter(SuppressionRecord.email == email.lower()).first()
        if rec:
            return True, rec.reason
    if domain:
        rec = db.query(SuppressionRecord).filter(SuppressionRecord.domain == domain.lower()).first()
        if rec:
            return True, rec.reason
    return False, ""


def _learn_company_pattern(db: Session, company: Company) -> Optional[EmailPattern]:
    """Learn domain email format strictly from credible discovered personal emails."""
    disc_emails = (
        db.query(Email)
        .filter(
            Email.company_id == company.id,
            Email.classification == "discovered",
            Email.is_role_address.is_(False),
            Email.is_suppressed.is_(False),
            Email.person_id.is_not(None),
            Email.domain == company.canonical_domain,
        )
        .all()
    )

    counter: Counter = Counter()
    samples: Dict[str, List[str]] = {}
    all_detected: List[tuple[str, str]] = []

    for em in disc_emails:
        person = db.query(Person).filter(Person.id == em.person_id).first()
        if not person:
            continue
        pat = detect_email_pattern(em.address, person.first_name, person.last_name)
        if pat:
            counter[pat] += 1
            samples.setdefault(pat, []).append(em.address)
            all_detected.append((pat, em.address))

    total = len(all_detected)
    if total == 0:
        return None

    top_pattern, top_count = counter.most_common(1)[0]
    exceptions = [addr for pat, addr in all_detected if pat != top_pattern]
    consistency = round(top_count / total, 3)

    # Store learned pattern record honestly (even if below inference threshold)
    existing = (
        db.query(EmailPattern)
        .filter(
            EmailPattern.company_id == company.id,
            EmailPattern.domain == company.canonical_domain,
            EmailPattern.pattern == top_pattern,
        )
        .first()
    )
    if existing:
        existing.support_count = top_count
        existing.total_samples = total
        existing.consistency_score = consistency
        existing.sample_emails_json = samples[top_pattern][:10]
        existing.exceptions_json = exceptions[:10]
        existing.updated_at = _utcnow()
        pattern_row = existing
    else:
        pattern_row = EmailPattern(
            company_id=company.id,
            domain=company.canonical_domain,
            pattern=top_pattern,
            support_count=top_count,
            total_samples=total,
            consistency_score=consistency,
            sample_emails_json=samples[top_pattern][:10],
            exceptions_json=exceptions[:10],
        )
        db.add(pattern_row)
    db.flush()

    min_req = 1 if settings.allow_single_sample_inference else max(2, settings.pattern_min_support)
    if top_count >= min_req and consistency >= 0.6:
        return pattern_row
    return None


def _update_batch_status(db: Session, batch_id: Optional[int]) -> None:
    if not batch_id:
        return
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if not batch:
        return
    jobs = db.query(CrawlJob).filter(CrawlJob.batch_id == batch_id).all()
    if not jobs:
        return
    statuses = [j.status for j in jobs]
    if any(s in ("queued", "running") for s in statuses):
        batch.status = "running"
    elif all(s == "failed" for s in statuses):
        batch.status = "failed"
    elif any(s in ("failed", "partial") for s in statuses):
        batch.status = "partial"
    else:
        batch.status = "complete"
    db.commit()


async def _process_job_async(job_id: int, run_search_enrichment: bool = False) -> None:
    t0 = time.monotonic()
    db = SessionLocal()
    logs: List[str] = []

    try:
        job = db.query(CrawlJob).filter(CrawlJob.id == job_id).first()
        if not job:
            return

        job.status = "running"
        job.stage = "normalizing_domain"
        job.started_at = _utcnow()
        db.commit()
        _update_batch_status(db, job.batch_id)

        norm_input = normalize_domain(job.input_domain)
        if not norm_input:
            job.status = "failed"
            job.stage = "invalid_domain"
            job.error_message = f"Invalid domain: {job.input_domain}"
            job.finished_at = _utcnow()
            db.commit()
            _update_batch_status(db, job.batch_id)
            return

        # Domain suppression check
        dom_suppressed, dom_reason = _is_suppressed(db, domain=norm_input)
        if dom_suppressed:
            job.status = "failed"
            job.stage = "suppressed"
            job.error_message = f"Domain is suppressed: {dom_reason}"
            job.finished_at = _utcnow()
            db.commit()
            _update_batch_status(db, job.batch_id)
            return

        # Stage 1: Crawl official website
        job.stage = "crawling_official_site"
        db.commit()
        crawler = await get_crawler_provider()
        job.provider = crawler.name
        db.commit()

        canonical_domain, pages, crawl_logs = await crawler.crawl_domain(
            norm_input, max_pages=settings.crawl_max_pages_per_domain
        )
        logs.extend(crawl_logs)
        # Accurately record actual provider used (in case Firecrawl fell back to HTTP)
        if pages:
            used_providers = sorted(set(p.provider for p in pages))
            job.provider = "+".join(used_providers)
            db.commit()

        # Upsert Company
        company = db.query(Company).filter(Company.canonical_domain == canonical_domain).first()
        if not company:
            company = Company(
                canonical_domain=canonical_domain,
                name=canonical_domain.split(".")[0].replace("-", " ").title(),
                website_url=f"https://{canonical_domain}",
                research_status="processing",
            )
            db.add(company)
            db.flush()
        else:
            company.research_status = "processing"
        job.company_id = company.id

        # Record CompanyDomain mapping
        rel_type = "primary" if norm_input == canonical_domain else "redirect"
        existing_cd = (
            db.query(CompanyDomain)
            .filter(CompanyDomain.company_id == company.id, CompanyDomain.domain == norm_input)
            .first()
        )
        if not existing_cd:
            db.add(
                CompanyDomain(
                    company_id=company.id,
                    input_domain=job.input_domain,
                    domain=norm_input,
                    relationship_type=rel_type,
                    resolved_url=pages[0].final_url if pages else f"https://{canonical_domain}",
                    confidence=1.0,
                )
            )
        db.commit()

        if not pages:
            company.research_status = "failed"
            job.status = "failed"
            job.stage = "no_pages_fetched"
            job.error_message = "No accessible HTML pages could be fetched (site unreachable, JS-only, or robots.txt blocked)."
            job.log_json = logs[-30:]
            job.duration_ms = int((time.monotonic() - t0) * 1000)
            job.finished_at = _utcnow()
            db.commit()
            _update_batch_status(db, job.batch_id)
            return

        # Persist Sources (provenance!)
        url_to_source: Dict[str, Source] = {}
        all_socials: Dict[str, str] = {}
        all_tech: set[str] = set()
        for pg in pages:
            src = Source(
                company_id=company.id,
                url=pg.final_url,
                source_type="company_page",
                publisher_domain=extract_domain_from_url(pg.final_url) or canonical_domain,
                page_title=pg.title[:400],
                crawl_provider=pg.provider,
                http_status=pg.http_status,
                excerpt=(pg.meta_description or pg.text[:240])[:500],
                robots_allowed=pg.robots_allowed,
                content_hash=pg.content_hash,
            )
            db.add(src)
            db.flush()
            url_to_source[pg.final_url] = src
            all_socials.update(pg.social_links)
            all_tech.update(pg.tech_signals)
        db.commit()

        # Parse any publicly linked relevant PDFs (press kits, media kits, brochures, team bios)
        discovered_pdfs = [u for pg in pages for u in (pg.pdf_links or [])]
        if discovered_pdfs:
            pdf_pages, pdf_logs = await extract_emails_from_pdfs(discovered_pdfs, canonical_domain, max_pdfs=2)
            logs.extend(pdf_logs)
            for ppg in pdf_pages:
                pages.append(ppg)
                psrc = Source(
                    company_id=company.id,
                    url=ppg.final_url,
                    source_type="document",
                    publisher_domain=extract_domain_from_url(ppg.final_url) or canonical_domain,
                    page_title=ppg.title[:400],
                    crawl_provider="pdf_pypdf",
                    http_status=ppg.http_status,
                    excerpt=ppg.text[:260],
                    robots_allowed=True,
                    content_hash=ppg.content_hash,
                )
                db.add(psrc)
                db.flush()
                url_to_source[ppg.final_url] = psrc
            db.commit()

        # Multi-source broader web search (SearXNG / Serper) + short-circuit cleanly if rate-limited
        all_search_results = []
        if run_search_enrichment:
            job.stage = "searching_public_web"
            db.commit()
            home_title = pages[0].og_site_name or (pages[0].title.split("|")[0].split("–")[0].split("-")[0].strip() if pages else company.name)
            search_name = home_title if 2 <= len(home_title) <= 45 else company.name
            queries = [
                f'site:{canonical_domain} (team OR leadership OR bio OR staff OR contact OR founder OR people OR about)',
                f'"{canonical_domain}" (email OR "@" OR founder OR CEO OR owner OR director OR "Dr.")',
                f'"{search_name}" site:linkedin.com/in',
            ]
            seen_sr_urls = set()
            extra_site_urls: List[str] = []
            already_crawled = {p.final_url.rstrip("/") for p in pages}

            for idx, q in enumerate(queries):
                res, sr_status = await run_search_with_status(q, max_results=settings.search_max_results)
                if idx == 0 and sr_status == "rate_limited":
                    logs.append("SearXNG upstream engines temporarily rate-limited/throttled; continuing with Firecrawl + site data.")
                    break
                if idx == 0 and sr_status == "offline":
                    logs.append("Web search offline; continuing with official-site crawl data.")
                    break
                for sr in res:
                    if sr.url in seen_sr_urls:
                        continue
                    seen_sr_urls.add(sr.url)
                    all_search_results.append(sr)
                    sr_dom = extract_domain_from_url(sr.url)
                    clean_sr_url = sr.url.rstrip("/")
                    if sr_dom == canonical_domain and clean_sr_url not in already_crawled and clean_sr_url not in extra_site_urls:
                        if not any(bad in clean_sr_url.lower() for bad in ("/blog/", "thank-you", "404", "privacy", "terms", "/login", "/signup", "/signin", "/auth/")):
                            extra_site_urls.append(clean_sr_url)

            if all_search_results:
                logs.append(f"Search ({all_search_results[0].provider}) found {len(all_search_results)} URLs across {len(queries)} queries")
                for sr in all_search_results[:20]:
                    src_sr = Source(
                        company_id=company.id,
                        url=sr.url,
                        source_type="search_result",
                        publisher_domain=extract_domain_from_url(sr.url),
                        page_title=sr.title,
                        crawl_provider=sr.provider,
                        excerpt=sr.snippet,
                    )
                    db.add(src_sr)
                    db.flush()
                    url_to_source[sr.url] = src_sr
                db.commit()

                # Actually crawl the top newly-discovered official-site URLs from search
                if extra_site_urls:
                    extra_pages, extra_logs = await crawl_specific_urls(extra_site_urls, canonical_domain, max_pages=4)
                    logs.extend(extra_logs)
                    for epg in extra_pages:
                        if epg.final_url.rstrip("/") in already_crawled:
                            continue
                        already_crawled.add(epg.final_url.rstrip("/"))
                        pages.append(epg)
                        esrc = Source(
                            company_id=company.id,
                            url=epg.final_url,
                            source_type="company_page",
                            publisher_domain=extract_domain_from_url(epg.final_url) or canonical_domain,
                            page_title=epg.title[:400],
                            crawl_provider=epg.provider,
                            http_status=epg.http_status,
                            excerpt=(epg.meta_description or epg.text[:240])[:500],
                            robots_allowed=epg.robots_allowed,
                            content_hash=epg.content_hash,
                        )
                        db.add(esrc)
                        db.flush()
                        url_to_source[epg.final_url] = esrc
                        all_socials.update(epg.social_links)
                        all_tech.update(epg.tech_signals)
                    db.commit()

        # Stage 2: Extract company profile, people, titles, and discovered emails
        job.stage = "extracting_entities"
        db.commit()
        comp_info, ext_people, ext_emails, ext_method = await extract_company_and_people(
            canonical_domain, pages, search_results=all_search_results
        )

        # Stage 2b: Public GitHub org enrichment (corporate @domain emails & team members!)
        gh = await enrich_from_public_github(canonical_domain, all_socials)
        if gh:
            logs.extend(gh.logs)
            if not comp_info.location and gh.location:
                comp_info.location = gh.location[:180]
            from app.services.extractor import ExtractedEmail, ExtractedPerson
            existing_email_set = {e.address for e in ext_emails}
            existing_person_norms = {normalize_person_name(p.full_name) for p in ext_people}

            # Persist GitHub source URLs
            gh_urls_seen = set()
            for gp in gh.people:
                if gp.source_url and gp.source_url not in url_to_source and gp.source_url not in gh_urls_seen:
                    gh_urls_seen.add(gp.source_url)
                    gsrc = Source(
                        company_id=company.id,
                        url=gp.source_url,
                        source_type="github_public",
                        publisher_domain="github.com",
                        page_title=f"GitHub: {gp.full_name}",
                        crawl_provider="github_api",
                        excerpt=gp.excerpt,
                    )
                    db.add(gsrc)
                    db.flush()
                    url_to_source[gp.source_url] = gsrc
                norm_g = normalize_person_name(gp.full_name)
                if norm_g and norm_g not in existing_person_norms:
                    existing_person_norms.add(norm_g)
                    ext_people.append(
                        ExtractedPerson(
                            full_name=gp.full_name,
                            title=gp.title,
                            source_url=gp.source_url or gh.org_url,
                            excerpt=gp.excerpt,
                            extraction_method="github_public",
                            confidence=0.80 if gp.public_email else 0.70,
                            profile_urls={"github": gp.profile_url},
                            explicit_email=gp.public_email,
                        )
                    )
            for addr, pname, src_url in gh.corporate_emails:
                if src_url and src_url not in url_to_source:
                    gsrc = Source(
                        company_id=company.id,
                        url=src_url,
                        source_type="github_public",
                        publisher_domain="github.com",
                        page_title=f"GitHub corporate email: {addr}",
                        crawl_provider="github_api",
                        excerpt=f"Public GitHub profile/commit email for {pname or gh.org_name}",
                    )
                    db.add(gsrc)
                    db.flush()
                    url_to_source[src_url] = gsrc
                if addr not in existing_email_set:
                    existing_email_set.add(addr)
                    ext_emails.append(
                        ExtractedEmail(
                            address=addr,
                            source_url=src_url or gh.org_url,
                            extraction_method="github_public",
                            excerpt=f"Public GitHub email ({pname or gh.org_name})",
                            associated_person_name=pname,
                            association_note=f"Explicitly published on public GitHub ({src_url})",
                        )
                    )
            db.commit()

        logs.append(f"Extraction ({ext_method}): {len(ext_people)} people, {len(ext_emails)} raw emails")

        company.name = comp_info.name
        company.description = comp_info.description
        company.company_summary = comp_info.summary
        company.industry = comp_info.industry
        company.business_model = comp_info.business_model
        if comp_info.location:
            company.location = comp_info.location
        if comp_info.size_indicator:
            company.size_indicator = comp_info.size_indicator
        company.services_json = comp_info.services
        company.website_url = pages[0].final_url
        company.social_links_json = {**(company.social_links_json or {}), **all_socials}
        company.tech_signals_json = sorted(set(company.tech_signals_json or []) | all_tech)
        company.last_researched_at = _utcnow()

        # Store tech/content signals
        existing_sig_labels = {s.label for s in db.query(CompanySignal).filter(CompanySignal.company_id == company.id).all()}
        home_src = url_to_source.get(pages[0].final_url)
        for tech in sorted(all_tech)[:12]:
            if tech not in existing_sig_labels:
                db.add(
                    CompanySignal(
                        company_id=company.id,
                        signal_type="tech_stack",
                        label=tech,
                        summary=f"Public HTML/script indicator for {tech}",
                        source_id=home_src.id if home_src else None,
                    )
                )
        for pg in pages:
            pl = pg.final_url.lower()
            if "careers" in pl or "jobs" in pl:
                if "Hiring / Careers Page" not in existing_sig_labels:
                    existing_sig_labels.add("Hiring / Careers Page")
                    db.add(
                        CompanySignal(
                            company_id=company.id,
                            signal_type="hiring",
                            label="Hiring / Careers Page",
                            summary=f"Active careers page observed at {pg.final_url}",
                            source_id=url_to_source[pg.final_url].id,
                        )
                    )
            if "blog" in pl or "newsroom" in pl or "podcast" in pl:
                if "Content Publishing" not in existing_sig_labels:
                    existing_sig_labels.add("Content Publishing")
                    db.add(
                        CompanySignal(
                            company_id=company.id,
                            signal_type="content",
                            label="Content Publishing",
                            summary=f"Public content/news page at {pg.final_url}",
                            source_id=url_to_source[pg.final_url].id,
                        )
                    )

        # Upsert people + employment history + claims
        norm_to_person: Dict[str, Person] = {}
        for ep in ext_people:
            norm_name = normalize_person_name(ep.full_name)
            first_name, last_name = split_person_name(ep.full_name)
            src = url_to_source.get(ep.source_url) or home_src

            # Reuse existing person if already tied to this company
            existing_emp = (
                db.query(EmploymentHistory)
                .join(Person, Person.id == EmploymentHistory.person_id)
                .filter(EmploymentHistory.company_id == company.id, Person.normalized_name == norm_name)
                .first()
            )
            if existing_emp:
                person = db.query(Person).filter(Person.id == existing_emp.person_id).first()
                if ep.profile_urls:
                    person.profile_urls_json = {**(person.profile_urls_json or {}), **ep.profile_urls}
            else:
                person = Person(
                    full_name=ep.full_name,
                    first_name=first_name,
                    last_name=last_name,
                    normalized_name=norm_name,
                    profile_urls_json=ep.profile_urls,
                    identity_confidence=ep.confidence,
                )
                db.add(person)
                db.flush()

            norm_to_person[norm_name] = person
            dept, seniority = infer_department_and_seniority(ep.title)

            emp = (
                db.query(EmploymentHistory)
                .filter(
                    EmploymentHistory.person_id == person.id,
                    EmploymentHistory.company_id == company.id,
                    EmploymentHistory.title == ep.title[:240],
                )
                .first()
            )
            if not emp:
                emp = EmploymentHistory(
                    person_id=person.id,
                    company_id=company.id,
                    title=ep.title[:240],
                    department=dept,
                    seniority=seniority,
                    is_current=True,
                    source_id=src.id if src else None,
                    evidence_excerpt=ep.excerpt[:500],
                    confidence=ep.confidence,
                )
                db.add(emp)
                db.flush()

            db.add(
                Claim(
                    subject_type="person",
                    subject_id=person.id,
                    claim_type="title",
                    claim_value=f"{ep.title} @ {company.name}",
                    excerpt=ep.excerpt[:400],
                    extraction_method=ep.extraction_method,
                    confidence=ep.confidence,
                    source_id=src.id if src else None,
                )
            )
        db.commit()

        # Store company description claim
        if company.company_summary:
            db.add(
                Claim(
                    subject_type="company",
                    subject_id=company.id,
                    claim_type="company_summary",
                    claim_value=company.company_summary[:500],
                    excerpt=company.description[:400],
                    extraction_method=comp_info.extraction_method,
                    confidence=0.82 if comp_info.extraction_method.startswith("llm") else 0.72,
                    source_id=home_src.id if home_src else None,
                )
            )

        # Stage 3: Store directly DISCOVERED emails
        discovered_count = 0
        emails_to_verify: List[Email] = []
        for ee in ext_emails:
            addr = ee.address.strip().lower()
            if "@" not in addr:
                continue
            dom = addr.split("@", 1)[1]
            suppressed, sup_reason = _is_suppressed(db, email=addr, domain=dom)
            src = url_to_source.get(ee.source_url) or home_src
            person_obj = norm_to_person.get(normalize_person_name(ee.associated_person_name)) if ee.associated_person_name else None

            existing_em = (
                db.query(Email)
                .filter(Email.address == addr, Email.company_id == company.id)
                .first()
            )
            if existing_em:
                if person_obj and not existing_em.person_id:
                    existing_em.person_id = person_obj.id
                    existing_em.association_note = ee.association_note[:300]
                if suppressed:
                    existing_em.is_suppressed = True
                    existing_em.classification = "suppressed"
                    existing_em.suppression_reason = sup_reason
                em_row = existing_em
            else:
                em_row = Email(
                    address=addr,
                    domain=dom,
                    company_id=company.id,
                    person_id=person_obj.id if person_obj else None,
                    classification="suppressed" if suppressed else "discovered",
                    is_role_address=is_role_address(addr),
                    is_suppressed=suppressed,
                    suppression_reason=sup_reason,
                    association_note=ee.association_note[:300],
                    source_id=src.id if src else None,
                )
                db.add(em_row)
                db.flush()
                discovered_count += 1
                db.add(
                    Claim(
                        subject_type="email",
                        subject_id=em_row.id,
                        claim_type="email_discovered",
                        claim_value=addr,
                        excerpt=ee.excerpt[:400],
                        extraction_method=ee.extraction_method,
                        confidence=0.92 if ee.extraction_method == "mailto" else 0.85,
                        source_id=src.id if src else None,
                    )
                )
            if not em_row.is_suppressed:
                emails_to_verify.append(em_row)
        db.commit()

        # Stage 4: Pattern Learning & Honest Email Pattern Experimentation
        job.stage = "inferring_patterns"
        db.commit()
        inferred_count = 0
        learned_pattern = _learn_company_pattern(db, company)

        # Quick MX check on canonical domain before generating any unconfirmed inferred candidates
        domain_has_mx = False
        if not learned_pattern and settings.allow_unconfirmed_dm_inference:
            from app.adapters.verifier import _resolve_dns_and_mx
            _dns_ok, domain_has_mx, _mxs, _note = await asyncio.to_thread(_resolve_dns_and_mx, company.canonical_domain)

        all_company_people = (
            db.query(Person)
            .join(EmploymentHistory, EmploymentHistory.person_id == Person.id)
            .filter(EmploymentHistory.company_id == company.id)
            .all()
        )
        # Deduplicate people & prioritize owners/executives/department heads for pattern experimentation
        unique_people_map: Dict[int, Person] = {}
        person_priority_rank: Dict[int, int] = {}
        sen_rank = {"executive": 4, "department_head": 3, "manager": 2, "specialist": 1, "unknown": 0}
        for p in all_company_people:
            unique_people_map[p.id] = p
            emp_p = (
                db.query(EmploymentHistory)
                .filter(EmploymentHistory.company_id == company.id, EmploymentHistory.person_id == p.id)
                .first()
            )
            person_priority_rank[p.id] = sen_rank.get(emp_p.seniority if emp_p else "unknown", 0)
        ordered_people = sorted(unique_people_map.values(), key=lambda x: person_priority_rank.get(x.id, 0), reverse=True)

        if learned_pattern:
            support_label = "high-support" if learned_pattern.support_count >= 2 else "single-sample"
            logs.append(
                f"Pattern ({support_label}): '{learned_pattern.pattern}' ({learned_pattern.support_count}/{learned_pattern.total_samples} samples)"
            )
            target_pattern = learned_pattern.pattern
            target_support = learned_pattern.support_count
            target_samples = learned_pattern.sample_emails_json[:3]
            max_candidates = 25
        elif domain_has_mx and ordered_people:
            # Experiment with the most standard corporate pattern for top executives/DMs ONLY
            target_pattern = "first" if len(ordered_people) <= 10 else "first.last"
            target_support = 0
            target_samples = []
            max_candidates = 6
            logs.append(
                f"No personal samples on {company.canonical_domain}; testing unconfirmed '{target_pattern}' pattern for top {min(max_candidates, len(ordered_people))} decision-maker(s) (MX valid)"
            )
        else:
            target_pattern = ""
            target_support = 0
            target_samples = []
            max_candidates = 0

        if target_pattern:
            generated_here = 0
            for person in ordered_people:
                if generated_here >= max_candidates:
                    break
                # Never overwrite or infer if person already has a discovered email
                has_disc = (
                    db.query(Email)
                    .filter(
                        Email.company_id == company.id,
                        Email.person_id == person.id,
                        Email.classification == "discovered",
                    )
                    .first()
                )
                if has_disc:
                    continue
                cand = generate_email_from_pattern(
                    target_pattern, person.first_name, person.last_name, company.canonical_domain
                )
                if not cand:
                    continue
                # If SMTP probe is disabled and pattern is unconfirmed, still skip generic/single-char locals
                local_c = cand.split("@", 1)[0]
                if len(local_c) < 2:
                    continue
                suppressed, sup_reason = _is_suppressed(db, email=cand, domain=company.canonical_domain)
                existing_cand = (
                    db.query(Email)
                    .filter(Email.address == cand, Email.company_id == company.id)
                    .first()
                )
                if not existing_cand:
                    if target_support >= 2:
                        note = f"Inferred from {target_support} discovered email(s) matching {target_pattern}"
                        claim_conf = round(min(0.68, 0.45 + 0.08 * target_support), 2)
                    elif target_support == 1:
                        note = f"Inferred from 1 discovered sample matching {target_pattern} (low confidence)"
                        claim_conf = 0.46
                    else:
                        alt_hint = f"first.last@{company.canonical_domain}" if target_pattern == "first" else f"first@{company.canonical_domain}"
                        note = f"Unconfirmed hypothesis ({target_pattern}; alt: {alt_hint}) — MX valid, mailbox not verified"
                        claim_conf = 0.36
                    em_inf = Email(
                        address=cand,
                        domain=company.canonical_domain,
                        company_id=company.id,
                        person_id=person.id,
                        classification="suppressed" if suppressed else "inferred",
                        pattern_used=target_pattern,
                        pattern_support_count=target_support,
                        is_role_address=False,
                        is_suppressed=suppressed,
                        suppression_reason=sup_reason,
                        association_note=note,
                    )
                    db.add(em_inf)
                    db.flush()
                    inferred_count += 1
                    generated_here += 1
                    db.add(
                        Claim(
                            subject_type="email",
                            subject_id=em_inf.id,
                            claim_type="email_inferred",
                            claim_value=cand,
                            excerpt=(
                                f"Pattern '{target_pattern}' supported by {', '.join(target_samples)}"
                                if target_samples
                                else note
                            ),
                            extraction_method="pattern_inference",
                            confidence=claim_conf,
                        )
                    )
                    if not suppressed:
                        emails_to_verify.append(em_inf)
            db.commit()

        # Stage 5: Verify emails (separate from discovery!)
        job.stage = "verifying_emails"
        db.commit()
        unique_to_verify = {e.id: e for e in emails_to_verify}.values()
        for em_row in list(unique_to_verify)[:25]:
            vr = await verify_email(em_row.address, em_row.classification)
            conf = vr.contact_confidence
            if em_row.classification == "inferred":
                if em_row.pattern_support_count >= 2:
                    conf = min(conf, 58.0)
                elif em_row.pattern_support_count == 1:
                    conf = min(conf, 46.0)
                else:
                    conf = min(conf, 36.0)
            em_row.verification_status = vr.final_status
            em_row.contact_confidence = conf
            em_row.last_checked_at = _utcnow()
            db.add(
                EmailVerification(
                    email_id=em_row.id,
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

        # Stage 6: Score all company people against ALL active campaigns
        job.stage = "scoring_decision_makers"
        db.commit()
        campaigns = db.query(Campaign).all()
        emps = db.query(EmploymentHistory).filter(EmploymentHistory.company_id == company.id, EmploymentHistory.is_current.is_(True)).all()
        for camp in campaigns:
            for emp in emps:
                person = db.query(Person).filter(Person.id == emp.person_id).first()
                if not person:
                    continue
                p_emails = db.query(Email).filter(Email.company_id == company.id, Email.person_id == person.id).all()
                scored = score_person_for_campaign(company, person, emp, p_emails, camp)
                existing_sc = (
                    db.query(QualificationScore)
                    .filter(
                        QualificationScore.campaign_id == camp.id,
                        QualificationScore.company_id == company.id,
                        QualificationScore.person_id == person.id,
                    )
                    .first()
                )
                if existing_sc:
                    for k, v in scored.items():
                        setattr(existing_sc, k, v)
                    existing_sc.calculated_at = _utcnow()
                else:
                    db.add(
                        QualificationScore(
                            campaign_id=camp.id,
                            company_id=company.id,
                            person_id=person.id,
                            **scored,
                        )
                    )
        company.research_status = "complete" if emps else "needs_review"
        job.status = "complete"
        job.stage = "done"
        job.pages_crawled = len(pages)
        job.people_found = len(emps)
        job.emails_discovered = discovered_count
        job.emails_inferred = inferred_count
        job.log_json = logs[-40:]
        job.duration_ms = int((time.monotonic() - t0) * 1000)
        job.finished_at = _utcnow()
        db.commit()
        _update_batch_status(db, job.batch_id)

    except Exception as exc:
        db.rollback()
        job = db.query(CrawlJob).filter(CrawlJob.id == job_id).first()
        if job:
            job.status = "failed"
            job.stage = "error"
            job.error_message = f"{type(exc).__name__}: {str(exc)[:400]}"
            job.log_json = logs[-30:]
            job.duration_ms = int((time.monotonic() - t0) * 1000)
            job.finished_at = _utcnow()
            if job.company_id:
                comp = db.query(Company).filter(Company.id == job.company_id).first()
                if comp:
                    comp.research_status = "failed"
            db.commit()
            _update_batch_status(db, job.batch_id)
    finally:
        db.close()


def run_job_sync(job_id: int, run_search_enrichment: bool = False) -> None:
    asyncio.run(_process_job_async(job_id, run_search_enrichment=run_search_enrichment))
