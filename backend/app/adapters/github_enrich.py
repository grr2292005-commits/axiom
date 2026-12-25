from __future__ import annotations

import re
import ssl
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.adapters.domain_utils import is_valid_candidate_email
from app.config import settings

CONSUMER_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com",
    "live.com", "icloud.com", "me.com", "proton.me", "protonmail.com",
    "users.noreply.github.com", "noreply.github.com", "aol.com", "msn.com",
}


@dataclass
class GitHubPerson:
    full_name: str
    title: str
    profile_url: str
    excerpt: str
    public_email: Optional[str] = None
    source_url: str = ""


@dataclass
class GitHubOrgEnrichment:
    org_name: str = ""
    org_url: str = ""
    org_email: Optional[str] = None
    location: str = ""
    bio: str = ""
    people: List[GitHubPerson] = field(default_factory=list)
    corporate_emails: List[Tuple[str, Optional[str], str]] = field(default_factory=list)  # (email, person_name, source_url)
    logs: List[str] = field(default_factory=list)


def _extract_github_org_login(social_links: Dict[str, str], canonical_domain: str) -> Optional[str]:
    gh_url = (social_links or {}).get("github") or ""
    if gh_url:
        m = re.search(r"github\.com/([A-Za-z0-9\-_]+)", gh_url, re.I)
        if m:
            login = m.group(1).strip()
            if login.lower() not in {"features", "topics", "pricing", "enterprise", "about", "login", "sponsors", "explore", "orgs"}:
                return login
    # Fallback: try matching GitHub org slug from canonical domain stem (e.g. posthog.com -> posthog)
    stem = re.sub(r"[^a-z0-9\-]", "", (canonical_domain or "").split(".", 1)[0].lower())
    if len(stem) >= 3:
        return stem
    return None


def _is_corporate_email_for_domain(email: str, canonical_domain: str) -> bool:
    if not email or "@" not in email:
        return False
    em = email.strip().lower()
    if not is_valid_candidate_email(em):
        return False
    dom = em.split("@", 1)[1]
    if dom in CONSUMER_EMAIL_DOMAINS or dom.endswith("noreply.github.com"):
        return False
    return dom == canonical_domain.lower() or dom.endswith("." + canonical_domain.lower())


def _headers() -> Dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "User-Agent": settings.crawl_user_agent,
    }
    if settings.github_token:
        h["Authorization"] = f"Bearer {settings.github_token}"
    return h


async def enrich_from_public_github(
    canonical_domain: str,
    social_links: Dict[str, str],
) -> Optional[GitHubOrgEnrichment]:
    """Politely fetch public GitHub org metadata, top public members, and corporate @domain commit emails."""
    if not settings.github_enrich_enabled:
        return None
    org_login = _extract_github_org_login(social_links, canonical_domain)
    if not org_login:
        return None

    out = GitHubOrgEnrichment(org_url=f"https://github.com/{org_login}")
    async with httpx.AsyncClient(
        headers=_headers(),
        timeout=8.0,
        verify=ssl.create_default_context(),
    ) as client:
        # 1) Public org metadata
        try:
            r_org = await client.get(f"https://api.github.com/orgs/{org_login}")
            if r_org.status_code == 403:
                out.logs.append("GitHub API rate limit reached; skipping GitHub enrichment.")
                return out
            if r_org.status_code != 200:
                return None
            org = r_org.json()
            # Verify the org actually belongs to this domain before trusting members/commits
            org_blog = str(org.get("blog") or "").lower()
            org_em_raw = str(org.get("email") or "").lower()
            if not (social_links or {}).get("github"):
                dom_l = canonical_domain.lower()
                if dom_l not in org_blog and dom_l not in org_em_raw:
                    return None
            out.org_name = str(org.get("name") or org_login)
            out.org_url = str(org.get("html_url") or out.org_url)
            out.location = str(org.get("location") or "")
            out.bio = str(org.get("description") or "")
            org_em = str(org.get("email") or "").strip().lower()
            if org_em and is_valid_candidate_email(org_em):
                out.org_email = org_em
                out.corporate_emails.append((org_em, None, out.org_url))
            out.logs.append(f"GitHub org '{org_login}' loaded (public_repos={org.get('public_repos', 0)})")
        except Exception as exc:
            out.logs.append(f"GitHub org fetch error: {type(exc).__name__}")
            return None

        # 2) Top public members & their public corporate emails
        try:
            r_mem = await client.get(
                f"https://api.github.com/orgs/{org_login}/public_members",
                params={"per_page": min(max(2, settings.github_max_members), 10)},
            )
            if r_mem.status_code == 200:
                members = r_mem.json() or []
                for m in members[: settings.github_max_members]:
                    login = m.get("login")
                    if not login:
                        continue
                    r_u = await client.get(f"https://api.github.com/users/{login}")
                    if r_u.status_code == 403:
                        out.logs.append("GitHub API rate limit hit during member lookup.")
                        break
                    if r_u.status_code != 200:
                        continue
                    u = r_u.json()
                    full_name = str(u.get("name") or "").strip()
                    pub_em = str(u.get("email") or "").strip().lower() or None
                    bio = str(u.get("bio") or "").strip()
                    profile_url = str(u.get("html_url") or f"https://github.com/{login}")
                    corp_em = pub_em if (pub_em and _is_corporate_email_for_domain(pub_em, canonical_domain)) else None
                    if full_name and " " in full_name:
                        # Infer conservative role label from public bio if explicit
                        role = "Team Member (GitHub)"
                        bl = bio.lower()
                        for kw, lbl in (
                            ("co-founder", "Co-founder"),
                            ("cofounder", "Co-founder"),
                            ("founder", "Founder"),
                            ("ceo", "CEO"),
                            ("cto", "CTO"),
                            ("head of", bio[:60]),
                            ("vp ", bio[:60]),
                            ("director", bio[:60]),
                            ("designer", "Designer"),
                            ("engineer", "Engineer"),
                        ):
                            if kw in bl:
                                role = lbl
                                break
                        out.people.append(
                            GitHubPerson(
                                full_name=full_name,
                                title=role,
                                profile_url=profile_url,
                                excerpt=(bio or f"Public member of github.com/{org_login}")[:240],
                                public_email=corp_em,
                                source_url=profile_url,
                            )
                        )
                    if corp_em:
                        out.corporate_emails.append((corp_em, full_name or None, profile_url))
        except Exception:
            pass

        # 3) Public top repo commits — strictly @<canonical_domain> corporate emails only!
        try:
            r_repos = await client.get(
                f"https://api.github.com/orgs/{org_login}/repos",
                params={"sort": "updated", "per_page": 2},
            )
            if r_repos.status_code == 200:
                repos = [rp for rp in (r_repos.json() or []) if not rp.get("fork")]
                seen_ce = {e[0] for e in out.corporate_emails}
                for rp in repos[:1]:
                    rname = rp.get("name")
                    if not rname:
                        continue
                    r_com = await client.get(
                        f"https://api.github.com/repos/{org_login}/{rname}/commits",
                        params={"per_page": 25},
                    )
                    if r_com.status_code != 200:
                        continue
                    for cm in (r_com.json() or []):
                        author = ((cm.get("commit") or {}).get("author") or {})
                        a_email = str(author.get("email") or "").strip().lower()
                        a_name = str(author.get("name") or "").strip()
                        c_url = str(cm.get("html_url") or rp.get("html_url") or out.org_url)
                        if a_email and a_email not in seen_ce and _is_corporate_email_for_domain(a_email, canonical_domain):
                            seen_ce.add(a_email)
                            clean_name = a_name if (a_name and " " in a_name and "bot" not in a_name.lower()) else None
                            out.corporate_emails.append((a_email, clean_name, c_url))
                            if clean_name and not any(p.full_name.lower() == clean_name.lower() for p in out.people):
                                out.people.append(
                                    GitHubPerson(
                                        full_name=clean_name,
                                        title="Contributor / Engineer (GitHub)",
                                        profile_url=out.org_url,
                                        excerpt=f"Public commit author on {org_login}/{rname}",
                                        public_email=a_email,
                                        source_url=c_url,
                                    )
                                )
                if out.corporate_emails:
                    out.logs.append(f"GitHub discovered {len(out.corporate_emails)} corporate @{canonical_domain} email(s)")
        except Exception:
            pass

    return out
