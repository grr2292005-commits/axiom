from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.adapters.crawler import CrawledPage
from app.adapters.domain_utils import (
    clean_domain_for_pattern,
    is_role_address,
    normalize_person_name,
)
from app.adapters.llm import llm_adapter

TITLE_KEYWORDS = [
    "co-founder", "cofounder", "founder", "chief executive officer", "ceo",
    "chief operating officer", "coo", "chief marketing officer", "cmo",
    "chief technology officer", "cto", "chief creative officer", "cco",
    "chief product officer", "cpo", "chief revenue officer", "cro",
    "chief financial officer", "cfo", "president", "owner", "chairman",
    "managing director", "managing partner", "general manager", "partner",
    "vice president", "vp of", "vp,", "vp ", "svp", "evp",
    "head of", "creative director", "art director", "marketing director",
    "operations director", "content director", "production director",
    "director of", "executive producer", "senior producer", "producer",
    "studio manager", "marketing manager", "content manager", "production manager",
    "partnerships manager", "product manager", "engineering manager",
    "brand manager", "growth manager", "community manager", "social media manager",
    "operations manager", "design lead", "tech lead", "team lead", "lead ",
    "editor", "videographer", "motion designer", "animator", "designer",
    "developer", "engineer", "strategist", "specialist", "architect",
    "director", "manager", "principal", "counsel", "advisor",
]

INDUSTRY_KEYWORDS = {
    "SaaS / Software": ["saas", "software", "platform", "cloud", "api", "workflow", "workspace", "app for", "dashboard"],
    "DevTools / Infrastructure": ["developer", "devtools", "sdk", "open-source", "open source", "database", "deployment", "ci/cd", "git", "observability"],
    "AI / Machine Learning": ["artificial intelligence", "ai-powered", "machine learning", "llm", "agents", "generative ai", "neural"],
    "Fintech / Payments": ["fintech", "payments", "banking", "billing", "invoice", "treasury", "payroll", "financial"],
    "E-commerce / Retail": ["ecommerce", "e-commerce", "shopify", "storefront", "checkout", "retail", "marketplace"],
    "Marketing / Creative Agency": ["agency", "creative studio", "video production", "branding", "digital marketing", "content studio", "design studio"],
    "Media / Publishing": ["podcast", "newsletter", "youtube", "media company", "publishing", "editorial", "magazine", "broadcast"],
    "Healthcare / Biotech": ["healthcare", "clinical", "patient", "medical", "biotech", "telehealth", "wellness"],
    "Education / EdTech": ["education", "courses", "learning", "students", "university", "edtech", "academy"],
    "Analytics / Data": ["analytics", "telemetry", "metrics", "session replay", "product analytics", "data warehouse", "bi "],
    "Consulting / Services": ["consulting", "advisory", "implementation partner", "professional services"],
}

# Words that look capitalized like names but are NOT people
NON_PERSON_WORDS = {
    "about", "team", "our", "company", "contact", "home", "blog", "careers", "privacy",
    "terms", "policy", "cookie", "cookies", "login", "signup", "sign", "get", "started",
    "learn", "more", "read", "view", "all", "see", "new", "york", "san", "francisco",
    "los", "angeles", "united", "states", "kingdom", "london", "berlin", "paris",
    "tokyo", "austin", "seattle", "chicago", "boston", "product", "pricing", "features",
    "solutions", "resources", "support", "help", "center", "enterprise", "security",
    "changelog", "status", "docs", "documentation", "customers", "case", "studies",
    "testimonials", "faq", "press", "news", "media", "legal", "copyright", "rights",
    "reserved", "inc", "llc", "ltd", "corp", "gmbh", "software", "platform", "cloud",
    "global", "digital", "creative", "studio", "media", "design", "group", "labs",
    "technologies", "ventures", "capital", "partners", "holdings", "services", "agency",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "meet", "leadership", "executive", "board",
    "founders", "people", "staff", "engineering", "marketing", "sales", "operations",
    "content", "production", "brand", "growth", "video", "web", "app", "api", "data",
    "open", "source", "follow", "subscribe", "join", "build", "built", "made", "free",
    "demo", "book", "call", "request", "start", "watch", "share", "download", "explore",
    "discover", "why", "how", "what", "when", "where", "who", "we", "you", "your", "the",
    "this", "that", "with", "from", "for", "and", "but", "not", "pro", "plus", "max",
    "senior", "junior", "head", "chief", "director", "manager", "lead", "founder",
    "co-founder", "ceo", "cto", "cmo", "coo", "cfo", "president", "owner", "vp",
    "nextjs", "react", "linear", "posthog", "resend", "stripe", "vercel", "google",
    "apple", "microsoft", "amazon", "meta", "github", "gitlab", "twitter", "linkedin",
    "youtube", "instagram", "facebook", "discord", "slack", "notion", "figma",
    "custom", "views", "view", "editor", "does", "issues", "cycles", "roadmap",
    "projects", "updates", "insights", "workflows", "settings", "notifications",
    "integrations", "templates", "analytics", "search", "filters", "command",
}

NAME_RE = re.compile(r"^[A-Z][a-zA-Z'\-]{1,22}(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z'\-]{1,24}$")
TITLE_LIKE_RE = re.compile(
    r"\b(" + "|".join(re.escape(k.strip()) for k in sorted(TITLE_KEYWORDS, key=len, reverse=True)) + r")\b",
    re.I,
)


@dataclass
class ExtractedPerson:
    full_name: str
    title: str
    source_url: str
    excerpt: str
    extraction_method: str  # json_ld | llm_local | llm_openrouter | heuristic
    confidence: float
    profile_urls: Dict[str, str] = field(default_factory=dict)
    explicit_email: Optional[str] = None


@dataclass
class ExtractedEmail:
    address: str
    source_url: str
    extraction_method: str  # mailto | regex | json_ld
    excerpt: str = ""
    associated_person_name: Optional[str] = None
    association_note: str = ""


@dataclass
class ExtractedCompanyInfo:
    name: str
    description: str
    summary: str
    industry: str
    business_model: str
    location: str
    size_indicator: str
    services: List[str]
    extraction_method: str


def _is_plausible_person_name(name: str, company_name: str = "") -> bool:
    clean = re.sub(r"\s+", " ", (name or "").strip())
    if not clean or len(clean) < 5 or len(clean) > 48:
        return False
    if not NAME_RE.match(clean):
        return False
    parts = [p.lower().strip(".") for p in clean.split()]
    if len(parts) < 2 or len(parts) > 3:
        return False
    if any(p in NON_PERSON_WORDS for p in parts):
        return False
    if company_name and clean.lower() == company_name.lower():
        return False
    if parts[0] == parts[-1]:
        return False
    return True


def _looks_like_external_company_person(title: str, company_name: str, canonical_domain: str) -> bool:
    """Filter out testimonial/investor quotes like 'Dylan Field — CEO, Figma' on linear.app/about."""
    tl = (title or "").strip()
    if not tl:
        return False
    m = re.search(r"\b(?:ceo|cto|cfo|coo|cmo|cpo|founder|co-founder|president|vp|director|head of [^,]+)\s*(?:,|at|of)\s+([A-Z][A-Za-z0-9 &.\-]{2,32})$", tl, flags=re.I)
    if not m:
        return False
    other = m.group(1).strip().lower()
    other = re.sub(r"\s*[-|].*$", "", other).strip()
    if other in {"the company", "linkedin", "product", "engineering", "marketing", "sales", "growth", "design", "operations", "content", "creative", "production", "analytics", "brand", "ai", "europe", "north america", "apac", "emea"}:
        return False
    comp_l = (company_name or "").lower().strip()
    dom_stem = canonical_domain.split(".", 1)[0].lower()
    if comp_l and (comp_l in other or other in comp_l):
        return False
    if dom_stem and (dom_stem in other or other in dom_stem):
        return False
    return True


def _clean_title(raw: str) -> str:
    t = re.sub(r"\]\(https?://[^)]+\)", "", raw or "")
    t = re.sub(r"\[([^\]]+)\]", r"\1", t)
    t = re.sub(r"\s+", " ", t.strip(" -–—|,;:/•·\n\t[]()"))
    t = re.sub(r"^at\s+.+$", "", t, flags=re.I).strip()
    if len(t) > 120:
        t = t[:120].rsplit(" ", 1)[0]
    return t


def _extract_from_json_ld(pages: List[CrawledPage]) -> tuple[dict, List[ExtractedPerson], List[ExtractedEmail]]:
    company_hints: dict = {}
    people: List[ExtractedPerson] = []
    emails: List[ExtractedEmail] = []

    def walk(node: dict, page_url: str):
        if not isinstance(node, dict):
            return
        if "@graph" in node and isinstance(node["@graph"], list):
            for child in node["@graph"]:
                if isinstance(child, dict):
                    walk(child, page_url)
            return

        ntype = str(node.get("@type") or "").lower()
        if any(k in ntype for k in ("organization", "corporation", "localbusiness", "company", "contactpoint")):
            if node.get("name") and not company_hints.get("name"):
                company_hints["name"] = str(node["name"])[:160]
            if node.get("description") and not company_hints.get("description"):
                company_hints["description"] = str(node["description"])[:600]
            if node.get("email"):
                em = str(node["email"]).replace("mailto:", "").strip().lower()
                if "@" in em:
                    emails.append(ExtractedEmail(address=em, source_url=page_url, extraction_method="json_ld", excerpt="JSON-LD Organization/ContactPoint.email"))
            cp = node.get("contactPoint")
            cp_list = cp if isinstance(cp, list) else ([cp] if isinstance(cp, dict) else [])
            for cp_item in cp_list:
                if isinstance(cp_item, dict):
                    walk({**cp_item, "@type": "ContactPoint"}, page_url)
            addr = node.get("address")
            if isinstance(addr, dict):
                loc_parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                loc = ", ".join([str(p) for p in loc_parts if p])
                if loc and not company_hints.get("location"):
                    company_hints["location"] = loc[:180]
            for rel_key in ("founder", "employee", "member"):
                rel = node.get(rel_key)
                rel_list = rel if isinstance(rel, list) else ([rel] if isinstance(rel, dict) else [])
                for person in rel_list:
                    if isinstance(person, dict):
                        walk({**person, "@type": "Person", "_rel": rel_key}, page_url)

        if "person" in ntype:
            name = str(node.get("name") or "").strip()
            job = _clean_title(str(node.get("jobTitle") or node.get("_rel") or ""))
            if name and _is_plausible_person_name(name, company_hints.get("name", "")):
                p_email = None
                if node.get("email"):
                    p_email = str(node["email"]).replace("mailto:", "").strip().lower()
                    if "@" in p_email:
                        emails.append(
                            ExtractedEmail(
                                address=p_email,
                                source_url=page_url,
                                extraction_method="json_ld",
                                excerpt=f"JSON-LD Person({name})",
                                associated_person_name=name,
                                association_note="Explicit JSON-LD Person.email property",
                            )
                        )
                profiles: Dict[str, str] = {}
                same_as = node.get("sameAs")
                same_list = same_as if isinstance(same_as, list) else ([same_as] if isinstance(same_as, str) else [])
                for s_url in same_list:
                    if isinstance(s_url, str) and "linkedin.com/in/" in s_url.lower():
                        profiles["linkedin"] = s_url
                    elif isinstance(s_url, str) and ("twitter.com/" in s_url.lower() or "x.com/" in s_url.lower()):
                        profiles["twitter"] = s_url
                people.append(
                    ExtractedPerson(
                        full_name=name,
                        title=job or "Leadership",
                        source_url=page_url,
                        excerpt=f"JSON-LD Person: {name} — {job or 'affiliated'}",
                        extraction_method="json_ld",
                        confidence=0.92 if job else 0.78,
                        profile_urls=profiles,
                        explicit_email=p_email,
                    )
                )

    for page in pages:
        for item in page.json_ld:
            walk(item, page.final_url)

    return company_hints, people, emails


def _extract_people_heuristic(pages: List[CrawledPage], company_name: str) -> List[ExtractedPerson]:
    """Deterministic pattern extraction for team/about/leadership pages when no LLM is active."""
    found: List[ExtractedPerson] = []
    seen = set()

    # Prioritize team/about/leadership pages
    def page_priority(p: CrawledPage) -> int:
        pl = p.final_url.lower()
        if any(k in pl for k in ("team", "leadership", "people", "founders", "management")):
            return 3
        if any(k in pl for k in ("about", "company", "who-we-are")):
            return 2
        return 1

    ordered = sorted(pages, key=page_priority, reverse=True)

    for page in ordered:
        # Strip markdown links like [Karri SaarinenCo-founder](https://...) into clean lines
        cleaned_lines: List[str] = []
        for raw_ln in page.markdown.splitlines():
            ln = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw_ln)
            ln = re.sub(r"^[#\-•*\s]+", "", ln).strip()
            # Separate glued CamelCase before Co-founder/CEO/CTO/etc. from Firecrawl markdown
            ln = re.sub(r"([a-z])(Co-?founder|Founder|CEO|CTO|CPO|COO|CMO|CFO|Head\s+of|VP\s+)", r"\1 — \2", ln)
            if 2 <= len(ln) <= 180:
                cleaned_lines.append(ln)
        lines = cleaned_lines

        for i, line in enumerate(lines):
            # Pattern A: "Jane Doe — Co-Founder & CEO" or "Jane Doe, Head of Content"
            # Note: use spaced hyphen/dash so hyphenated surnames like "Joe Au-Yeung" stay intact
            sep_match = re.match(
                r"^([A-Z][a-zA-Z'\-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z'\-]+)\s*(?:—|–|\s-\s|,|\||·|:)\s*(.{3,90})$",
                line,
            )
            if sep_match:
                cand_name = sep_match.group(1).strip()
                cand_title = _clean_title(sep_match.group(2))
                if _is_plausible_person_name(cand_name, company_name) and TITLE_LIKE_RE.search(cand_title):
                    key = normalize_person_name(cand_name)
                    if key not in seen:
                        seen.add(key)
                        found.append(
                            ExtractedPerson(
                                full_name=cand_name,
                                title=cand_title,
                                source_url=page.final_url,
                                excerpt=line[:260],
                                extraction_method="heuristic",
                                confidence=0.78 if page_priority(page) >= 2 else 0.64,
                            )
                        )
                    continue

            # Pattern B: Name on one line, title on the immediately following line
            if _is_plausible_person_name(line, company_name) and i + 1 < len(lines):
                nxt = lines[i + 1]
                if 2 <= len(nxt) <= 75 and TITLE_LIKE_RE.search(nxt) and not _is_plausible_person_name(nxt, company_name):
                    key = normalize_person_name(line)
                    if key not in seen:
                        seen.add(key)
                        excerpt = f"{line} | {nxt}"
                        found.append(
                            ExtractedPerson(
                                full_name=line,
                                title=_clean_title(nxt),
                                source_url=page.final_url,
                                excerpt=excerpt[:260],
                                extraction_method="heuristic",
                                confidence=0.76 if page_priority(page) >= 2 else 0.62,
                            )
                        )
                    continue

            # Pattern C: Inline sentence "founded by Jane Doe" / "led by CEO Jane Doe"
            for pat in [
                re.compile(r"(?:founded|co-founded|started|led)\s+by\s+([A-Z][a-zA-Z'\-]+\s+[A-Z][a-zA-Z'\-]+)", re.I),
                re.compile(r"\b(CEO|CTO|CMO|COO|Founder|Co-Founder|President|Managing Director|Creative Director|Head of [A-Za-z]+)\s+([A-Z][a-zA-Z'\-]+\s+[A-Z][a-zA-Z'\-]+)"),
            ]:
                for m in pat.finditer(line):
                    if pat.groups == 1:
                        cand_name = m.group(1).strip()
                        cand_title = "Co-Founder / Founder" if "co-found" in line.lower() else ("Founder" if "found" in line.lower() else "Executive")
                    else:
                        cand_title = _clean_title(m.group(1))
                        cand_name = m.group(2).strip()
                    if _is_plausible_person_name(cand_name, company_name):
                        key = normalize_person_name(cand_name)
                        if key not in seen:
                            seen.add(key)
                            found.append(
                                ExtractedPerson(
                                    full_name=cand_name,
                                    title=cand_title,
                                    source_url=page.final_url,
                                    excerpt=line[:260],
                                    extraction_method="heuristic",
                                    confidence=0.70,
                                )
                            )

    return found[:40]


def _extract_industry_and_model(text: str) -> Tuple[str, str, str]:
    tl = (text or "").lower()
    best_ind = "Technology / General"
    best_hits = 0
    for industry, kws in INDUSTRY_KEYWORDS.items():
        hits = sum(1 for k in kws if k in tl)
        if hits > best_hits:
            best_hits = hits
            best_ind = industry
    if best_hits == 0:
        best_ind = "Unknown"

    if any(k in tl for k in ("pricing", "free trial", "subscribe", "per seat", "per month", "enterprise plan", "saas")):
        biz_model = "SaaS / Subscription"
    elif any(k in tl for k in ("agency", "our clients", "book a call", "case studies", "retainer", "studio")):
        biz_model = "Services / Agency"
    elif any(k in tl for k in ("add to cart", "shop now", "free shipping", "storefront", "checkout")):
        biz_model = "E-commerce / DTC"
    elif any(k in tl for k in ("open source", "open-source", "github")):
        biz_model = "Open Source / Commercial"
    elif any(k in tl for k in ("b2b", "enterprise", "teams")):
        biz_model = "B2B"
    else:
        biz_model = "Unknown"

    # Coarse location signal
    location = ""
    loc_match = re.search(
        r"\b(San Francisco,?\s*CA|New York,?\s*NY|Los Angeles,?\s*CA|Austin,?\s*TX|Seattle,?\s*WA|Boston,?\s*MA|Chicago,?\s*IL|London,?\s*UK|Berlin,?\s*Germany|Toronto,?\s*Canada|Amsterdam,?\s*Netherlands|Remote[- ]first|Headquartered in [A-Za-z ,]{3,40})\b",
        text or "",
    )
    if loc_match:
        location = loc_match.group(1).strip()

    return best_ind, biz_model, location


def _guess_company_name(canonical_domain: str, pages: List[CrawledPage], json_ld_name: str = "") -> str:
    if json_ld_name:
        return json_ld_name
    if pages:
        if pages[0].og_site_name:
            return pages[0].og_site_name
        title = pages[0].title or ""
        if title:
            # Often "Linear – Plan and build products" or "PostHog | Open-source..."
            part = re.split(r"\s*[|\-–—:]\s*", title)[0].strip()
            if 2 <= len(part) <= 45:
                return part
    base = canonical_domain.split(".", 1)[0]
    return base.replace("-", " ").replace("_", " ").title()


def _extract_from_search_snippets(
    canonical_domain: str,
    company_name: str,
    search_results: list,
) -> tuple[List[ExtractedPerson], List[ExtractedEmail]]:
    """Extract honestly labeled people/titles & emails from public search snippets (SearXNG/Serper)."""
    people: List[ExtractedPerson] = []
    emails: List[ExtractedEmail] = []
    seen_norm = set()
    seen_em = set()
    comp_l = (company_name or "").lower().strip()
    dom_stem = canonical_domain.split(".", 1)[0].lower()

    from app.adapters.domain_utils import extract_emails_from_text

    for sr in search_results or []:
        title = str(getattr(sr, "title", "") or "")
        snippet = str(getattr(sr, "snippet", "") or "")
        url = str(getattr(sr, "url", "") or "")
        blob = f"{title} {snippet}"
        blob_l = blob.lower()

        # Any explicit email matching the target domain found in public search snippets
        for addr in extract_emails_from_text(blob):
            if addr.endswith(f"@{canonical_domain}") and addr not in seen_em:
                seen_em.add(addr)
                emails.append(
                    ExtractedEmail(
                        address=addr,
                        source_url=url,
                        extraction_method="search_snippet",
                        excerpt=snippet[:240] or title[:240],
                    )
                )

        # LinkedIn public profile search snippets: "Name - Role at Company | LinkedIn"
        if "linkedin.com/in/" in url.lower():
            # Require strict match on canonical domain, domain stem (>= 6 chars), or exact company name (>= 5 chars)
            strict_dom_hit = canonical_domain in blob_l or (len(dom_stem) >= 6 and dom_stem in blob_l)
            strict_comp_hit = bool(comp_l and len(comp_l) >= 5 and comp_l in blob_l and comp_l not in {"dr. jill gross - seattle grief"})
            if not (strict_dom_hit or strict_comp_hit):
                continue
            cleaned_title = re.sub(r"\s*\|\s*LinkedIn\s*$", "", title, flags=re.I).strip()
            m = re.match(
                r"^((?:Dr\.?\s+)?[A-Z][a-zA-Z'\-]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-zA-Z'\-]+)(?:,\s*(?:Ph\.?D\.?|Psy\.?D\.?|M\.?D\.?|D\.?O\.?|M\.?B\.?A\.?|Esq\.?|LMFT|LCSW))?\s*(?:[-–—|])\s*(.+)$",
                cleaned_title,
            )
            if m:
                cand_name = m.group(1).strip()
                cand_role = _clean_title(m.group(2))
                # Drop trailing "at Company" clutter cleanly only if very long
                cand_role = re.sub(r"\s+@\s+.+$", "", cand_role).strip()
                base_check = re.sub(r"^Dr\.?\s+", "", cand_name, flags=re.I)
                if _is_plausible_person_name(base_check, company_name) and cand_role:
                    norm = normalize_person_name(cand_name)
                    if norm not in seen_norm:
                        seen_norm.add(norm)
                        people.append(
                            ExtractedPerson(
                                full_name=cand_name,
                                title=cand_role[:100],
                                source_url=url,
                                excerpt=(snippet or title)[:260],
                                extraction_method="search_snippet",
                                confidence=0.74,
                                profile_urls={"linkedin": url.split("?")[0]},
                            )
                        )
    return people, emails


def _extract_practitioners_and_founders(pages: List[CrawledPage], canonical_domain: str, company_name: str) -> List[ExtractedPerson]:
    """Catch solo practitioners, doctors, therapists, attorneys, and eponymous-domain owners (e.g. Dr. Jill Gross)."""
    found: List[ExtractedPerson] = []
    seen = set()
    dom_stem = re.sub(r"[^a-z]", "", canonical_domain.split(".", 1)[0].lower())

    dr_re = re.compile(
        r"\b(?:DR\.?|Dr\.?|Doctor)[ \t]+([A-Z][a-zA-Z'\-]+[ \t]+[A-Z][a-zA-Z'\-]+)(?:[ \t]*,[ \t]*(Ph\.?D\.?|Psy\.?D\.?|M\.?D\.?|D\.?O\.?|D\.?D\.?S\.?|LMFT|LCSW|LPC|Esq\.?))?"
    )
    cred_re = re.compile(
        r"\b([A-Z][a-zA-Z'\-]+[ \t]+[A-Z][a-zA-Z'\-]+)[ \t]*,[ \t]*(Ph\.?D\.?|Psy\.?D\.?|M\.?D\.?|D\.?O\.?|D\.?D\.?S\.?|LMFT|LCSW|LPC|Esq\.?|CPA)\b"
    )

    for page in pages[:6]:
        sample = f"{page.title}\n{page.markdown[:5000]}"
        for m in dr_re.finditer(sample):
            bare = m.group(1).strip()
            cred = (m.group(2) or "").strip()
            if bare.isupper():
                bare = bare.title()
            if not _is_plausible_person_name(bare, ""):
                continue
            compact = re.sub(r"[^a-z]", "", bare.lower())
            is_owner = (compact in dom_stem) or (dom_stem in f"dr{compact}") or ("bio" in page.final_url.lower())
            title_parts = []
            if is_owner:
                title_parts.append("Owner / Principal")
            if cred:
                title_parts.append(cred)
            if any(k in sample.lower() for k in ("therapist", "counsel", "psycholog")):
                title_parts.append("Therapist / Counselor")
            elif any(k in sample.lower() for k in ("dentist", "dental")):
                title_parts.append("Dentist")
            elif any(k in sample.lower() for k in ("physician", "clinic", "patient")):
                title_parts.append("Physician")
            role_title = " · ".join(title_parts) if title_parts else "Principal / Owner"
            norm = normalize_person_name(bare)
            if norm not in seen:
                seen.add(norm)
                found.append(
                    ExtractedPerson(
                        full_name=f"Dr. {bare}",
                        title=role_title[:100],
                        source_url=page.final_url,
                        excerpt=sample[max(0, m.start() - 40):m.end() + 80].replace("\n", " ").strip()[:260],
                        extraction_method="heuristic",
                        confidence=0.84 if is_owner else 0.72,
                    )
                )

        for m in cred_re.finditer(sample):
            bare = m.group(1).strip()
            cred = m.group(2).strip()
            if not _is_plausible_person_name(bare, company_name):
                continue
            norm = normalize_person_name(bare)
            if norm in seen:
                continue
            seen.add(norm)
            compact = re.sub(r"[^a-z]", "", bare.lower())
            is_owner = compact in dom_stem
            found.append(
                ExtractedPerson(
                    full_name=bare,
                    title=f"Owner / Principal · {cred}" if is_owner else f"Licensed Practitioner ({cred})",
                    source_url=page.final_url,
                    excerpt=sample[max(0, m.start() - 40):m.end() + 80].replace("\n", " ").strip()[:260],
                    extraction_method="heuristic",
                    confidence=0.80 if is_owner else 0.68,
                )
            )
    return found


async def extract_company_and_people(
    canonical_domain: str,
    pages: List[CrawledPage],
    search_results: Optional[list] = None,
) -> tuple[ExtractedCompanyInfo, List[ExtractedPerson], List[ExtractedEmail], str]:
    """Combine JSON-LD, local LLM (if reachable), and deterministic heuristics with clear method tags."""
    j_company, j_people, j_emails = _extract_from_json_ld(pages)

    company_name = _guess_company_name(canonical_domain, pages, j_company.get("name", ""))
    combined_text = "\n".join([(p.title or "") + "\n" + (p.meta_description or "") + "\n" + p.text[:3500] for p in pages[:5]])
    industry, biz_model, loc_guess = _extract_industry_and_model(combined_text)
    description = j_company.get("description") or (pages[0].meta_description if pages else "")
    location = j_company.get("location") or loc_guess

    # Collect all directly discovered emails from HTML mailto & text
    emails: List[ExtractedEmail] = list(j_emails)
    seen_emails = {e.address for e in emails}
    for page in pages:
        for addr in page.mailto_emails:
            if addr not in seen_emails:
                seen_emails.add(addr)
                emails.append(
                    ExtractedEmail(
                        address=addr,
                        source_url=page.final_url,
                        extraction_method="mailto",
                        excerpt=f"Direct mailto: link on {urlparse(page.final_url).path or '/'}",
                    )
                )
        for addr in page.text_emails:
            if addr not in seen_emails:
                seen_emails.add(addr)
                # Grab short surrounding context for evidence excerpt
                idx = page.text.lower().find(addr)
                excerpt = page.text[max(0, idx - 60) : idx + len(addr) + 60].replace("\n", " ").strip() if idx >= 0 else f"Found in page text on {page.final_url}"
                emails.append(
                    ExtractedEmail(
                        address=addr,
                        source_url=page.final_url,
                        extraction_method="regex",
                        excerpt=excerpt[:260],
                    )
                )

    # Attempt LLM extraction if local llama.cpp/Ollama or OpenRouter is available
    extraction_method = "heuristic"
    llm_people: List[ExtractedPerson] = []
    company_info_summary = description or f"Official website {canonical_domain} researched across {len(pages)} page(s)."
    services_list: List[str] = []
    size_indicator = ""

    # Prepare compact context focusing on about/team/leadership pages
    def _llm_page_score(p: CrawledPage) -> int:
        pl = p.final_url.lower()
        return (
            3 if any(k in pl for k in ("team", "leadership", "people", "founders")) else
            2 if any(k in pl for k in ("about", "company", "contact")) else 1
        )

    top_pages = sorted(pages, key=_llm_page_score, reverse=True)[:4]
    context_chunks = []
    for p in top_pages:
        context_chunks.append(f"SOURCE_URL: {p.final_url}\nTITLE: {p.title}\nCONTENT:\n{p.markdown[:2200]}")
    context_text = "\n\n---\n\n".join(context_chunks)

    system_prompt = (
        "You extract factual company and leadership information strictly from the provided web page excerpts. "
        "Do NOT invent names, titles, or emails. Only include facts explicitly stated in the text. "
        "Return strict JSON matching this schema:\n"
        '{"company_name":"","industry":"","business_model":"","location":"","size_indicator":"",'
        '"summary":"","services":[],"people":[{"full_name":"","title":"","source_url":"","excerpt":"","email":""}]}'
    )
    user_prompt = f"DOMAIN: {canonical_domain}\n\n{context_text[:9000]}"

    llm_data, llm_method = await llm_adapter.extract_json(system_prompt, user_prompt)
    if llm_data is not None:
        extraction_method = llm_method
        if isinstance(llm_data.get("company_name"), str) and llm_data["company_name"].strip():
            company_name = llm_data["company_name"].strip()[:160]
        if isinstance(llm_data.get("industry"), str) and llm_data["industry"].strip():
            industry = llm_data["industry"].strip()[:120]
        if isinstance(llm_data.get("business_model"), str) and llm_data["business_model"].strip():
            biz_model = llm_data["business_model"].strip()[:120]
        if isinstance(llm_data.get("location"), str) and llm_data["location"].strip():
            location = llm_data["location"].strip()[:180]
        if isinstance(llm_data.get("size_indicator"), str):
            size_indicator = llm_data["size_indicator"].strip()[:80]
        if isinstance(llm_data.get("summary"), str) and llm_data["summary"].strip():
            company_info_summary = llm_data["summary"].strip()[:600]
        if isinstance(llm_data.get("services"), list):
            services_list = [str(s)[:80] for s in llm_data["services"][:8] if s]

        valid_urls = {p.final_url for p in pages}
        for item in (llm_data.get("people") or [])[:30]:
            if not isinstance(item, dict):
                continue
            fn = str(item.get("full_name") or "").strip()
            tl = _clean_title(str(item.get("title") or ""))
            src = str(item.get("source_url") or (pages[0].final_url if pages else f"https://{canonical_domain}")).strip()
            if src not in valid_urls and pages:
                src = pages[0].final_url
            exc = str(item.get("excerpt") or "").strip()[:260]
            em = str(item.get("email") or "").strip().lower() or None
            if fn and _is_plausible_person_name(fn, company_name):
                # Only accept LLM email if it was actually observed in crawled text/mailto!
                verified_em = em if (em and em in seen_emails) else None
                llm_people.append(
                    ExtractedPerson(
                        full_name=fn,
                        title=tl or "Team Member",
                        source_url=src,
                        excerpt=exc or f"Extracted via {llm_method} from {src}",
                        extraction_method=llm_method,
                        confidence=0.84 if tl else 0.70,
                        explicit_email=verified_em,
                    )
                )

    # Merge people (JSON-LD > LLM > heuristic > practitioner/owner > public search snippets), deduplicated
    heuristic_people = _extract_people_heuristic(pages, company_name)
    practitioner_people = _extract_practitioners_and_founders(pages, canonical_domain, company_name)
    search_people, search_emails = _extract_from_search_snippets(canonical_domain, company_name, search_results or [])

    for se in search_emails:
        if se.address not in seen_emails:
            seen_emails.add(se.address)
            emails.append(se)

    merged_people: List[ExtractedPerson] = []
    seen_norm = set()
    for p in j_people + llm_people + heuristic_people + practitioner_people + search_people:
        if _looks_like_external_company_person(p.title, company_name, canonical_domain):
            continue
        norm = normalize_person_name(p.full_name)
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        merged_people.append(p)

    # Associate discovered personal emails with people ONLY when name matches local part clearly
    from app.adapters.domain_utils import split_person_name as _split_name

    for em in emails:
        if em.associated_person_name or is_role_address(em.address):
            continue
        local = em.address.split("@", 1)[0].lower()
        local_clean = re.sub(r"[^a-z]", "", local)
        matched: List[ExtractedPerson] = []
        for p in merged_people:
            first_raw, last_raw = _split_name(p.full_name)
            f = clean_domain_for_pattern(first_raw)
            l = clean_domain_for_pattern(last_raw)
            if not f or not l:
                continue
            if local_clean in {f"{f}{l}", f"{f[0]}{l}", f"{f}{l[0]}", f"{l}{f}"}:
                matched.append(p)
            elif len(f) >= 2 and local_clean == f and f not in {"hi", "hr", "pr", "it", "ai", "go", "me", "us", "uk"}:
                # Match unique exact first name (incl. 2-letter names like "bu@resend.com" -> Bu Kinoshita)
                same_first = [x for x in merged_people if clean_domain_for_pattern(_split_name(x.full_name)[0]) == f]
                if len(same_first) == 1:
                    matched.append(p)
        if len(matched) == 1:
            em.associated_person_name = matched[0].full_name
            em.association_note = f"Local part '{local}' uniquely matches {matched[0].full_name}"
            if not matched[0].explicit_email:
                matched[0].explicit_email = em.address

    company_info = ExtractedCompanyInfo(
        name=company_name,
        description=description[:600],
        summary=company_info_summary[:600],
        industry=industry,
        business_model=biz_model,
        location=location[:180],
        size_indicator=size_indicator,
        services=services_list,
        extraction_method=extraction_method,
    )

    return company_info, merged_people, emails, extraction_method
