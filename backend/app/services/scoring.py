from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from app.models import Campaign, Company, Email, EmploymentHistory, Person, QualificationScore


SENIORITY_AUTHORITY_SCORES = {
    "executive": 92.0,
    "department_head": 78.0,
    "manager": 60.0,
    "specialist": 40.0,
    "unknown": 32.0,
}


def _compute_company_fit(company: Company, campaign: Campaign) -> Tuple[float, str]:
    blob = " ".join(
        [
            company.industry or "",
            company.business_model or "",
            company.description or "",
            company.company_summary or "",
            " ".join(company.services_json or []),
            " ".join(company.tech_signals_json or []),
        ]
    ).lower()

    target_inds = [t.lower().strip() for t in (campaign.target_industries or []) if t]
    if not target_inds:
        return 60.0, "No target industries specified (neutral fit)"

    hits = [t for t in target_inds if t in blob]
    if len(hits) >= 3:
        return 92.0, f"Strong industry/signal match ({', '.join(hits[:4])})"
    if len(hits) == 2:
        return 80.0, f"Good match ({', '.join(hits)})"
    if len(hits) == 1:
        return 68.0, f"Partial match ({hits[0]})"
    if company.industry and company.industry != "Unknown":
        return 45.0, f"Industry '{company.industry}' outside primary target list"
    return 50.0, "Limited company profile text available"


def _compute_authority(title: str, seniority: str) -> Tuple[float, str]:
    tl = (title or "").lower()
    base = SENIORITY_AUTHORITY_SCORES.get(seniority, 35.0)
    if any(k in tl for k in ("co-founder", "cofounder", "founder", "ceo", "owner", "president")):
        base = max(base, 95.0)
        return base, "Executive founder/owner-level buying authority"
    if any(k in tl for k in ("managing director", "managing partner", "coo", "cmo", "cto", "cro", "cco", "chief ")):
        base = max(base, 88.0)
        return base, "C-suite / executive authority"
    if any(k in tl for k in ("vp ", "vp,", "vice president", "svp", "head of")):
        base = max(base, 80.0)
        return base, "VP / department-head authority"
    if "director" in tl:
        base = max(base, 74.0)
        return base, "Director-level decision-making authority"
    if any(k in tl for k in ("executive producer", "senior manager", "lead")):
        base = max(base, 65.0)
        return base, "Senior manager / influential lead"
    return base, f"Estimated from seniority tier: {seniority}"


def _compute_service_relevance(
    title: str,
    department: str,
    campaign: Campaign,
) -> Tuple[float, str]:
    tl = (title or "").lower()
    neg_hits = [k for k in (campaign.negative_role_keywords or []) if k.lower() in tl]
    if neg_hits:
        return 18.0, f"Deprioritized role keyword: {', '.join(neg_hits)}"

    pos_keywords = [k.lower().strip() for k in (campaign.target_role_keywords or []) if k]
    target_depts = {d.lower().strip() for d in (campaign.target_departments or []) if d}

    # Earlier keywords in campaign config carry slightly more weight
    matched_kw: List[str] = []
    kw_score = 0.0
    for idx, kw in enumerate(pos_keywords):
        if kw in tl:
            matched_kw.append(kw)
            bonus = 24.0 if idx < 10 else 16.0
            kw_score += bonus

    dept_match = (department or "").lower() in target_depts
    base = 34.0 + min(kw_score, 58.0)
    if dept_match:
        base += 10.0

    # Cap at 98
    score = min(98.0, max(15.0, base))
    if matched_kw:
        return round(score, 1), f"Matched offer keywords: {', '.join(matched_kw[:4])}"
    if dept_match:
        return round(score, 1), f"Department '{department}' aligns with campaign"
    return round(score, 1), f"Indirect relevance ({department})"


def _compute_evidence_quality(
    employment: EmploymentHistory,
    person: Person,
    has_source: bool,
    has_discovered_email: bool,
) -> Tuple[float, str]:
    score = 35.0
    reasons = []
    if has_source:
        score += 25.0
        reasons.append("source URL linked")
    if employment.evidence_excerpt:
        score += 15.0
        reasons.append("excerpt captured")
    if employment.confidence >= 0.85:
        score += 15.0
        reasons.append("high-confidence structured/LLM extraction")
    elif employment.confidence >= 0.70:
        score += 8.0
        reasons.append("moderate extraction confidence")
    if has_discovered_email:
        score += 10.0
        reasons.append("corroborated by discovered email")

    # Freshness penalty if older than 180 days
    if employment.observed_at:
        obs = employment.observed_at
        if obs.tzinfo is None:
            obs = obs.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - obs).days
        if age_days > 180:
            score -= 15.0
            reasons.append(f"stale ({age_days}d old)")

    return round(min(100.0, max(10.0, score)), 1), "; ".join(reasons) or "limited provenance"


def _compute_contact_confidence(best_email: Optional[Email]) -> Tuple[float, str]:
    if best_email is None or best_email.classification == "unknown":
        return 0.0, "No reliable personal email yet"
    if best_email.is_suppressed or best_email.classification == "suppressed":
        return 0.0, "Email is suppressed (do not contact)"
    if best_email.is_role_address:
        return round(min(30.0, best_email.contact_confidence or 25.0), 1), "Generic role inbox only — not a primary decision-maker email"
    if best_email.classification == "discovered":
        base = best_email.contact_confidence or 75.0
        return round(base, 1), f"Discovered personal email ({best_email.verification_status})"
    if best_email.classification == "inferred":
        base = min(60.0, best_email.contact_confidence or 44.0)
        return round(base, 1), f"Inferred pattern '{best_email.pattern_used}' ({best_email.verification_status})"
    return 0.0, "Unknown email confidence"


def _pick_best_email(emails: List[Email]) -> Optional[Email]:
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


def score_person_for_campaign(
    company: Company,
    person: Person,
    employment: EmploymentHistory,
    person_emails: List[Email],
    campaign: Campaign,
) -> dict:
    best_email = _pick_best_email(person_emails)
    has_disc = any(e.classification == "discovered" and not e.is_suppressed for e in person_emails)

    auth, auth_why = _compute_authority(employment.title, employment.seniority)
    rel, rel_why = _compute_service_relevance(employment.title, employment.department, campaign)
    fit, fit_why = _compute_company_fit(company, campaign)
    ev, ev_why = _compute_evidence_quality(employment, person, bool(employment.source_id), has_disc)
    contact, contact_why = _compute_contact_confidence(best_email)

    w = campaign.weights_json or {}
    wa = float(w.get("authority", 0.25))
    wr = float(w.get("service_relevance", 0.30))
    wf = float(w.get("company_fit", 0.20))
    we = float(w.get("evidence_quality", 0.15))
    wc = float(w.get("contact_confidence", 0.10))
    total_w = wa + wr + wf + we + wc
    if total_w <= 0:
        total_w = 1.0

    # Key principle from Section 11.3: a high-authority relevant decision-maker with
    # an unknown email must remain competitive; contact confidence is weighted low (10%)
    # and displayed separately.
    overall = (auth * wa + rel * wr + fit * wf + ev * we + contact * wc) / total_w
    overall = round(min(100.0, max(0.0, overall)), 1)

    if overall >= 76 and rel >= 65:
        priority = "critical"
    elif overall >= 62:
        priority = "high"
    elif overall >= 46:
        priority = "medium"
    else:
        priority = "low"

    email_note = (
        f"Email: {best_email.classification} ({best_email.verification_status})."
        if best_email
        else "Email: unknown (still review if role fits)."
    )
    rationale = f"{employment.title} at {company.name}. {rel_why}. {auth_why}. {email_note}"

    return {
        "company_fit_score": round(fit, 1),
        "authority_score": round(auth, 1),
        "service_relevance_score": round(rel, 1),
        "evidence_score": round(ev, 1),
        "contact_confidence_score": round(contact, 1),
        "overall_score": overall,
        "outreach_priority": priority,
        "rationale": rationale,
        "score_breakdown_json": {
            "authority": {"score": round(auth, 1), "weight": wa, "reason": auth_why},
            "service_relevance": {"score": round(rel, 1), "weight": wr, "reason": rel_why},
            "company_fit": {"score": round(fit, 1), "weight": wf, "reason": fit_why},
            "evidence_quality": {"score": round(ev, 1), "weight": we, "reason": ev_why},
            "contact_confidence": {"score": round(contact, 1), "weight": wc, "reason": contact_why},
        },
    }


def recompute_campaign_scores(db, campaign_id: int) -> int:
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        return 0

    employments = db.query(EmploymentHistory).filter(EmploymentHistory.is_current.is_(True)).all()
    count = 0
    for emp in employments:
        company = db.query(Company).filter(Company.id == emp.company_id).first()
        person = db.query(Person).filter(Person.id == emp.person_id).first()
        if not company or not person:
            continue
        p_emails = db.query(Email).filter(Email.company_id == company.id, Email.person_id == person.id).all()
        scored = score_person_for_campaign(company, person, emp, p_emails, campaign)

        existing = (
            db.query(QualificationScore)
            .filter(
                QualificationScore.campaign_id == campaign.id,
                QualificationScore.company_id == company.id,
                QualificationScore.person_id == person.id,
            )
            .first()
        )
        if existing:
            for k, v in scored.items():
                setattr(existing, k, v)
            existing.calculated_at = datetime.now(timezone.utc)
        else:
            db.add(
                QualificationScore(
                    campaign_id=campaign.id,
                    company_id=company.id,
                    person_id=person.id,
                    **scored,
                )
            )
        count += 1

    db.commit()
    return count
