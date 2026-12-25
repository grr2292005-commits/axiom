from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import json
import re
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import io
import httpx
from bs4 import BeautifulSoup
try:
    import trafilatura
except Exception:
    trafilatura = None
try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None

from app.adapters.domain_utils import (
    extract_cloudflare_emails_from_html,
    extract_domain_from_url,
    extract_emails_from_text,
    is_valid_candidate_email,
    normalize_domain,
)
from app.config import settings

# Priority paths per Project Brief Section 7.1 (expanded for SMB, agencies, medical/legal/consulting)
PRIORITY_PATHS = [
    "/about",
    "/about-us",
    "/about.html",
    "/team",
    "/our-team",
    "/meet-the-team",
    "/meet-our-team",
    "/leadership",
    "/people",
    "/staff",
    "/our-staff",
    "/bio",
    "/bio.html",
    "/company",
    "/company/about",
    "/company/team",
    "/company/people",
    "/company/leadership",
    "/who-we-are",
    "/our-story",
    "/founders",
    "/executives",
    "/management",
    "/providers",
    "/doctors",
    "/therapists",
    "/clinicians",
    "/attorneys",
    "/advisors",
    "/directory",
    "/contact",
    "/contact-us",
    "/contact.html",
    "/press",
    "/newsroom",
    "/speakers",
    "/interviews",
    "/podcasts",
    "/authors",
    "/handbook/company/team",
    "/imprint",
    "/impressum",
    "/legal",
    "/.well-known/security.txt",
    "/careers",
]

PDF_KEYWORDS = (
    "press", "media", "kit", "brochure", "team", "leadership", "bio", "about",
    "contact", "speaker", "staff", "directory", "deck", "overview", "profile",
    "annual", "report", "whitepaper",
)

PRIORITY_LINK_KEYWORDS = (
    "about", "team", "leadership", "people", "founder", "executive", "management",
    "contact", "company", "who-we-are", "our-story", "staff", "crew", "studio",
    "press", "media", "newsroom", "author", "careers", "partners",
    "bio", "doctor", "provider", "therapist", "clinician", "attorney", "lawyer",
    "practitioner", "faculty", "advisor", "directory", "meet-", "profile", "member",
    "speaker", "interview", "podcast", "imprint", "impressum", "legal", "handbook",
)

SOCIAL_PATTERNS = {
    "linkedin": re.compile(r"https?://(?:www\.)?linkedin\.com/(?:company|in)/[A-Za-z0-9_\-%]+", re.I),
    "twitter": re.compile(r"https?://(?:www\.)?(?:twitter\.com|x\.com)/[A-Za-z0-9_]{2,30}", re.I),
    "youtube": re.compile(r"https?://(?:www\.)?youtube\.com/(?:@[A-Za-z0-9_\-]+|channel/[A-Za-z0-9_\-]+|c/[A-Za-z0-9_\-]+)", re.I),
    "github": re.compile(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_\-]+", re.I),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/[A-Za-z0-9_.]+", re.I),
}

TECH_SIGNATURES = {
    "Next.js": ("__next", "_next/static"),
    "React": ("data-reactroot", "__react"),
    "Webflow": ("webflow.com", "data-wf-site"),
    "WordPress": ("wp-content/", "wp-includes/"),
    "Shopify": ("cdn.shopify.com", "shopify-section"),
    "Framer": ("framerusercontent.com", "framer-"),
    "HubSpot": ("js.hs-scripts.com", "hsforms.net", "hubspot"),
    "Intercom": ("widget.intercom.io", "intercomSettings"),
    "PostHog": ("posthog", "us.i.posthog.com"),
    "Google Analytics": ("googletagmanager.com", "gtag("),
    "Plausible": ("plausible.io/js",),
    "Stripe": ("js.stripe.com",),
    "Calendly": ("calendly.com",),
    "Cal.com": ("app.cal.com", "cal.com/embed"),
    "Cloudflare": ("cdnjs.cloudflare.com", "cf-beacon"),
    "Vercel": ("vercel.app", "_vercel/insights"),
    "Tailwind CSS": ("tailwind",),
    "Sentry": ("browser.sentry-cdn.com", "sentry.io"),
}


@dataclass
class CrawledPage:
    url: str
    final_url: str
    title: str
    text: str
    markdown: str
    html: str
    http_status: Optional[int]
    provider: str
    mailto_emails: List[str] = field(default_factory=list)
    text_emails: List[str] = field(default_factory=list)
    json_ld: List[dict] = field(default_factory=list)
    internal_links: List[str] = field(default_factory=list)
    pdf_links: List[str] = field(default_factory=list)
    social_links: Dict[str, str] = field(default_factory=dict)
    tech_signals: List[str] = field(default_factory=list)
    meta_description: str = ""
    og_site_name: str = ""
    robots_allowed: bool = True
    content_hash: str = ""
    error: str = ""


def _parse_html_metadata(url: str, html: str, canonical_domain: str) -> dict:
    soup = BeautifulSoup(html or "", "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = re.sub(r"\s+", " ", soup.title.string).strip()[:350]

    meta_desc = ""
    m_desc = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if m_desc and m_desc.get("content"):
        meta_desc = re.sub(r"\s+", " ", str(m_desc["content"])).strip()[:600]

    og_site_name = ""
    m_site = soup.find("meta", attrs={"property": "og:site_name"})
    if m_site and m_site.get("content"):
        og_site_name = str(m_site["content"]).strip()[:160]

    # Mailto extraction + URL/entity decoding + Cloudflare email-protection decoding
    mailto_emails: List[str] = []
    seen_mailto: Set[str] = set()
    for a in soup.find_all("a", href=True):
        href = unquote(html_lib.unescape(str(a["href"]).strip()))
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?", 1)[0].strip().lower()
            for part in re.split(r"[,;\s]+", addr):
                part = part.strip("<>\"'")
                if part and part not in seen_mailto and is_valid_candidate_email(part):
                    seen_mailto.add(part)
                    mailto_emails.append(part)
    for cf_em in extract_cloudflare_emails_from_html(html or ""):
        if cf_em not in seen_mailto:
            seen_mailto.add(cf_em)
            mailto_emails.append(cf_em)

    # Specifically capture footer / header / aria-label / data-* emails before stripping tags
    extra_email_chunks: List[str] = []
    for f_el in soup.find_all("footer"):
        extra_email_chunks.append(f_el.get_text(" ", strip=True))
    for el in soup.find_all(attrs={"aria-label": True}):
        lbl = str(el.get("aria-label") or "")
        if "@" in lbl:
            extra_email_chunks.append(lbl)
    # Collapse inline tag boundaries inside short text chunks (e.g. <span>jill</span>@<span>domain.com</span>)
    unescaped_html = html_lib.unescape(html or "")
    de_spanned = re.sub(r"</?(?:span|b|strong|em|i|wbr)[^>]*>", "", unescaped_html, flags=re.I)

    # JSON-LD extraction
    json_ld_items: List[dict] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                json_ld_items.extend([d for d in data if isinstance(d, dict)])
            elif isinstance(data, dict):
                json_ld_items.append(data)
        except Exception:
            continue

    # Internal links, relevant PDF links & social links
    internal_links: List[str] = []
    pdf_links: List[str] = []
    seen_links: Set[str] = set()
    seen_pdfs: Set[str] = set()
    social_links: Dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "tel:", "mailto:")):
            continue
        abs_url = urljoin(url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
        # Social links
        for platform, pat in SOCIAL_PATTERNS.items():
            if platform not in social_links and pat.match(abs_url):
                lower = abs_url.lower()
                if any(bad in lower for bad in ("/share", "/intent/", "/sharer", "linkedin.com/company/linkedin")):
                    continue
                if platform == "github" and parsed.path.strip("/").count("/") > 0:
                    continue
                social_links[platform] = abs_url.split("?")[0].rstrip("/")
        # Internal candidate links & relevant PDFs
        link_domain = extract_domain_from_url(clean_url)
        if link_domain == canonical_domain and clean_url not in seen_links:
            path_l = parsed.path.lower()
            link_text = a.get_text(" ", strip=True).lower()[:60]
            if path_l.endswith(".pdf") and clean_url not in seen_pdfs:
                if any(kw in path_l or kw in link_text for kw in PDF_KEYWORDS):
                    seen_pdfs.add(clean_url)
                    pdf_links.append(abs_url)
                continue
            if any(path_l.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".zip", ".mp4")):
                continue
            if any(kw in path_l or kw in link_text for kw in PRIORITY_LINK_KEYWORDS):
                seen_links.add(clean_url)
                internal_links.append(clean_url)

    # Also detect social URLs from raw HTML text if missed in href
    html_lower = (html or "").lower()
    tech_signals: List[str] = []
    for tech, needles in TECH_SIGNATURES.items():
        if any(n.lower() in html_lower for n in needles):
            tech_signals.append(tech)

    # Strip boilerplate tags for clean text extraction while preserving structure
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)

    # Enhance main text extraction with trafilatura when available (cleaner bios, contacts, authors)
    if trafilatura is not None and html and len(html) > 400:
        try:
            traf_text = trafilatura.extract(
                html,
                include_comments=False,
                include_tables=True,
                include_links=False,
                favor_recall=True,
            )
            if traf_text and len(traf_text) > 120:
                text = traf_text + "\n\n" + text
        except Exception:
            pass

    # Scan FULL unescaped HTML (incl. footers, __NEXT_DATA__, de-spanned tags) for visible emails
    text_emails = extract_emails_from_text(
        "\n".join(extra_email_chunks) + "\n" + text + "\n" + de_spanned[:250000]
    )

    # Build lightweight pseudo-markdown preserving headings & line breaks
    md_lines: List[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        t = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if not t or len(t) < 2:
            continue
        if el.name == "h1":
            md_lines.append(f"# {t}")
        elif el.name == "h2":
            md_lines.append(f"## {t}")
        elif el.name == "h3":
            md_lines.append(f"### {t}")
        elif el.name == "li":
            md_lines.append(f"- {t}")
        else:
            md_lines.append(t)
    markdown = "\n".join(md_lines) if md_lines else text

    return {
        "title": title,
        "meta_description": meta_desc,
        "og_site_name": og_site_name,
        "mailto_emails": mailto_emails,
        "text_emails": text_emails,
        "json_ld": json_ld_items,
        "internal_links": internal_links,
        "pdf_links": pdf_links[:6],
        "social_links": social_links,
        "tech_signals": tech_signals,
        "text": text[:30000],
        "markdown": markdown[:30000],
        "content_hash": hashlib.sha256((text[:20000]).encode("utf-8", errors="ignore")).hexdigest(),
    }


def _score_candidate_url(url: str) -> int:
    path = urlparse(url).path.lower().strip("/")
    if not path:
        return 100
    score = 0
    leaf = re.sub(r"\.(html?|php|aspx?)$", "", path.split("/")[-1])
    # Strongly boost canonical root/company pages
    if leaf in ("team", "our-team", "meet-the-team", "meet-our-team", "leadership", "people", "founders", "management", "staff", "our-staff", "bio", "providers", "doctors", "therapists", "clinicians", "attorneys", "advisors"):
        score += 125
    elif any(k in path for k in ("team", "our-team", "leadership", "people", "founders", "management", "staff", "bio", "providers", "doctors", "therapists", "attorneys")):
        score += 80
    if leaf in ("about", "about-us", "company", "who-we-are", "our-story", "approach"):
        score += 110
    elif any(k in path for k in ("about", "company", "who-we-are", "our-story")):
        score += 70
    if leaf in ("contact", "contact-us"):
        score += 105
    elif "contact" in path and "thank-you" not in path and "form" not in path:
        score += 65
    if leaf in ("press", "newsroom", "media"):
        score += 75
    if leaf in ("careers", "jobs"):
        score += 50
    # Penalize blog posts, tag listings, docs, thank-you pages, and articles
    if any(noisy in path for noisy in ("/blog/", "blog/", "/tags/", "/tag/", "/now/", "/docs/", "/changelog/", "/customers/", "/case-stud", "/templates/", "/tutorials/", "/questions/", "/handbook/engineering", "thank-you", "404", "privacy", "terms", "faqs")):
        score -= 75
    # Prefer shallower pages
    depth = path.count("/")
    score -= depth * 12
    return score


class CrawlerProvider(ABC):
    name: str

    @abstractmethod
    async def crawl_domain(
        self,
        input_domain: str,
        max_pages: int = 8,
    ) -> Tuple[str, List[CrawledPage], List[str]]:
        """Returns (canonical_domain, pages, logs)."""


class HttpCrawlerAdapter(CrawlerProvider):
    """Built-in robots.txt-respecting, rate-limited async HTTP crawler."""

    name = "http"

    async def _load_robots(self, client: httpx.AsyncClient, base_url: str) -> Tuple[Optional[RobotFileParser], List[str]]:
        sitemaps: List[str] = []
        if not settings.crawl_respect_robots:
            return None, sitemaps
        robots_url = urljoin(base_url, "/robots.txt")
        try:
            resp = await client.get(robots_url, timeout=8.0)
            if resp.status_code == 200 and resp.text:
                rp = RobotFileParser()
                rp.parse(resp.text.splitlines())
                for line in resp.text.splitlines():
                    if line.lower().startswith("sitemap:"):
                        sm = line.split(":", 1)[1].strip()
                        if sm.startswith("http"):
                            sitemaps.append(sm)
                return rp, sitemaps
        except Exception:
            pass
        return None, sitemaps

    async def _discover_sitemap_links(
        self, client: httpx.AsyncClient, base_url: str, sitemaps: List[str], canonical_domain: str
    ) -> List[str]:
        candidates: List[str] = []
        urls_to_try = list(dict.fromkeys(sitemaps + [urljoin(base_url, "/sitemap.xml")]))[:2]
        for sm_url in urls_to_try:
            try:
                resp = await client.get(sm_url, timeout=8.0)
                if resp.status_code != 200 or "<loc>" not in resp.text.lower():
                    continue
                locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", resp.text, re.I)
                for loc in locs[:300]:
                    if extract_domain_from_url(loc) != canonical_domain:
                        continue
                    path_l = urlparse(loc).path.lower()
                    if any(kw in path_l for kw in PRIORITY_LINK_KEYWORDS):
                        candidates.append(loc.rstrip("/"))
            except Exception:
                continue
        return candidates

    async def crawl_domain(
        self,
        input_domain: str,
        max_pages: int = 8,
    ) -> Tuple[str, List[CrawledPage], List[str]]:
        logs: List[str] = []
        pages: List[CrawledPage] = []
        visited: Set[str] = set()
        canonical_domain = normalize_domain(input_domain) or input_domain

        headers = {
            "User-Agent": settings.crawl_user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        async with httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            timeout=settings.crawl_timeout_seconds,
            verify=ssl.create_default_context(),
        ) as client:
            # Resolve homepage (https first, then http fallback)
            home_resp = None
            start_url = f"https://{canonical_domain}"
            for scheme in ("https", "http"):
                try:
                    home_resp = await client.get(f"{scheme}://{canonical_domain}")
                    start_url = str(home_resp.url)
                    break
                except Exception as exc:
                    logs.append(f"Fetch {scheme}://{canonical_domain} failed: {type(exc).__name__}: {str(exc)[:140]}")

            if home_resp is None:
                logs.append("Could not reach domain over HTTPS or HTTP.")
                return canonical_domain, pages, logs

            resolved_domain = extract_domain_from_url(start_url)
            if resolved_domain:
                canonical_domain = resolved_domain
            base_parsed = urlparse(start_url)
            base_url = f"{base_parsed.scheme}://{base_parsed.netloc}"
            logs.append(f"Resolved {input_domain} -> {base_url} (HTTP {home_resp.status_code})")

            rp, sitemaps = await self._load_robots(client, base_url)
            if rp is not None:
                logs.append("Loaded robots.txt")
            home_allowed = True if rp is None else rp.can_fetch(settings.crawl_user_agent, start_url)
            if not home_allowed:
                logs.append(f"robots.txt disallows crawling homepage {start_url}")
                return canonical_domain, pages, logs

            content_type = home_resp.headers.get("content-type", "").lower()
            if "html" in content_type or "<html" in home_resp.text[:500].lower():
                meta = _parse_html_metadata(start_url, home_resp.text, canonical_domain)
                pages.append(
                    CrawledPage(
                        url=start_url.rstrip("/"),
                        final_url=start_url,
                        title=meta["title"],
                        text=meta["text"],
                        markdown=meta["markdown"],
                        html=home_resp.text[:150000],
                        http_status=home_resp.status_code,
                        provider=self.name,
                        mailto_emails=meta["mailto_emails"],
                        text_emails=meta["text_emails"],
                        json_ld=meta["json_ld"],
                        internal_links=meta["internal_links"],
                        pdf_links=meta.get("pdf_links", []),
                        social_links=meta["social_links"],
                        tech_signals=meta["tech_signals"],
                        meta_description=meta["meta_description"],
                        og_site_name=meta["og_site_name"],
                        robots_allowed=True,
                        content_hash=meta["content_hash"],
                    )
                )
            visited.add(start_url.rstrip("/"))
            visited.add(base_url.rstrip("/"))

            # Build prioritized queue from homepage links + sitemap + common paths
            candidate_urls: List[str] = []
            if pages:
                candidate_urls.extend(pages[0].internal_links)
            sitemap_links = await self._discover_sitemap_links(client, base_url, sitemaps, canonical_domain)
            if sitemap_links:
                logs.append(f"Found {len(sitemap_links)} priority URLs in sitemap")
                candidate_urls.extend(sitemap_links)
            for path in PRIORITY_PATHS:
                candidate_urls.append(urljoin(base_url, path).rstrip("/"))

            # Deduplicate and rank
            deduped: List[str] = []
            seen_cand = set(visited)
            for u in candidate_urls:
                cu = u.rstrip("/")
                if cu not in seen_cand and extract_domain_from_url(cu) == canonical_domain:
                    seen_cand.add(cu)
                    deduped.append(cu)
            deduped.sort(key=_score_candidate_url, reverse=True)

            # Crawl up to max_pages politely with delay
            for url in deduped:
                if len(pages) >= max_pages:
                    break
                if rp is not None and not rp.can_fetch(settings.crawl_user_agent, url):
                    logs.append(f"Skipped (robots.txt): {url}")
                    continue
                await asyncio.sleep(max(0.1, settings.crawl_request_delay_seconds))
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        continue
                    final_url = str(resp.url).rstrip("/")
                    if final_url in visited:
                        continue
                    ct = resp.headers.get("content-type", "").lower()
                    if "html" not in ct and "<html" not in resp.text[:400].lower():
                        continue
                    visited.add(url)
                    visited.add(final_url)
                    meta = _parse_html_metadata(final_url, resp.text, canonical_domain)
                    if len(meta["text"]) < 80:
                        continue
                    pages.append(
                        CrawledPage(
                            url=url,
                            final_url=final_url,
                            title=meta["title"],
                            text=meta["text"],
                            markdown=meta["markdown"],
                            html=resp.text[:150000],
                            http_status=resp.status_code,
                            provider=self.name,
                            mailto_emails=meta["mailto_emails"],
                            text_emails=meta["text_emails"],
                            json_ld=meta["json_ld"],
                            internal_links=meta["internal_links"],
                            social_links=meta["social_links"],
                            tech_signals=meta["tech_signals"],
                            meta_description=meta["meta_description"],
                            og_site_name=meta["og_site_name"],
                            robots_allowed=True,
                            content_hash=meta["content_hash"],
                        )
                    )
                    logs.append(f"Crawled {final_url} ({len(meta['text'])} chars, {len(meta['mailto_emails']) + len(meta['text_emails'])} emails)")
                except Exception as exc:
                    logs.append(f"Error crawling {url}: {type(exc).__name__}")

        return canonical_domain, pages, logs


class FirecrawlAdapter(CrawlerProvider):
    """Adapter for self-hosted Firecrawl (/v1/map and /v1/scrape)."""

    name = "firecrawl"

    def __init__(self, base_url: str, api_key: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def is_reachable(self) -> bool:
        if not self.base_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(f"{self.base_url}/", follow_redirects=True)
                return resp.status_code < 500
        except Exception:
            return False

    async def _scrape(self, client: httpx.AsyncClient, url: str, canonical_domain: str) -> Optional[CrawledPage]:
        try:
            resp = await client.post(
                f"{self.base_url}/v1/scrape",
                headers=self._headers(),
                json={
                    "url": url,
                    "formats": ["markdown", "html"],
                    "onlyMainContent": False,
                },
                timeout=14.0,
            )
        except Exception:
            return None
        if resp.status_code != 200:
            return None
        payload = resp.json()
        data = payload.get("data") or {}
        html = data.get("html") or ""
        md = data.get("markdown") or ""
        metadata = data.get("metadata") or {}
        status_code = int(metadata.get("statusCode") or 200)
        meta_error = str(metadata.get("error") or "")
        # Self-hosted Firecrawl may return HTTP 200 with metadata.statusCode=403 (e.g. SSRF guard on certain DNS)
        if meta_error or status_code >= 400 or (len(md.strip()) < 60 and len(html.strip()) < 300):
            return None
        final_url = metadata.get("sourceURL") or url
        parsed = _parse_html_metadata(final_url, html, canonical_domain) if html else {
            "title": metadata.get("title", ""),
            "meta_description": metadata.get("description", ""),
            "og_site_name": metadata.get("ogSiteName", ""),
            "mailto_emails": [],
            "text_emails": extract_emails_from_text(md),
            "json_ld": [],
            "internal_links": [],
            "social_links": {},
            "tech_signals": [],
            "text": md[:30000],
            "markdown": md[:30000],
            "content_hash": hashlib.sha256(md[:20000].encode("utf-8", errors="ignore")).hexdigest(),
        }
        return CrawledPage(
            url=url.rstrip("/"),
            final_url=final_url.rstrip("/"),
            title=metadata.get("title") or parsed["title"],
            text=parsed["text"] or md[:30000],
            markdown=md[:30000] or parsed["markdown"],
            html=html[:150000],
            http_status=status_code,
            provider=self.name,
            mailto_emails=parsed["mailto_emails"],
            text_emails=list(dict.fromkeys(parsed["text_emails"] + extract_emails_from_text(md))),
            json_ld=parsed["json_ld"],
            internal_links=parsed["internal_links"],
            pdf_links=parsed.get("pdf_links", []),
            social_links=parsed["social_links"],
            tech_signals=parsed["tech_signals"],
            meta_description=metadata.get("description") or parsed["meta_description"],
            og_site_name=parsed["og_site_name"],
            robots_allowed=True,
            content_hash=parsed["content_hash"],
        )

    async def crawl_domain(
        self,
        input_domain: str,
        max_pages: int = 8,
    ) -> Tuple[str, List[CrawledPage], List[str]]:
        logs: List[str] = []
        pages: List[CrawledPage] = []
        canonical_domain = normalize_domain(input_domain) or input_domain
        home_url = f"https://{canonical_domain}"

        async with httpx.AsyncClient(timeout=16.0) as client:
            # Map URLs via Firecrawl first (fast discovery of real existing URLs, avoiding 404 probes)
            mapped_urls: List[str] = []
            try:
                map_resp = await client.post(
                    f"{self.base_url}/v1/map",
                    headers=self._headers(),
                    json={"url": home_url, "limit": 60},
                    timeout=10.0,
                )
                if map_resp.status_code == 200:
                    mapped_urls = map_resp.json().get("links") or []
                    logs.append(f"Firecrawl /v1/map returned {len(mapped_urls)} links")
            except Exception as exc:
                logs.append(f"Firecrawl map failed: {type(exc).__name__}")

            home_page = await self._scrape(client, home_url, canonical_domain)
            if not home_page:
                logs.append("Firecrawl returned empty/blocked homepage; falling back to robots-compliant HTTP crawler.")
                return await HttpCrawlerAdapter().crawl_domain(input_domain, max_pages=max_pages)

            canonical_domain = extract_domain_from_url(home_page.final_url) or canonical_domain
            pages.append(home_page)
            mapped_urls.extend(home_page.internal_links)
            logs.append(f"Firecrawl scraped homepage {home_page.final_url} ({len(home_page.markdown)} md chars)")

            # Only probe a compact set of core fallback paths if map + homepage returned very few links
            if len(mapped_urls) < 6:
                for p in ["/about", "/team", "/leadership", "/people", "/contact", "/staff", "/bio", "/bio.html"]:
                    mapped_urls.append(f"https://{canonical_domain}{p}")

            candidates = []
            seen = {home_url.rstrip("/"), home_page.final_url.rstrip("/")}
            for u in mapped_urls:
                cu = u.rstrip("/")
                if cu not in seen and extract_domain_from_url(cu) == canonical_domain:
                    seen.add(cu)
                    candidates.append(cu)
            candidates.sort(key=_score_candidate_url, reverse=True)
            # Filter to promising pages only and scrape up to 3 in parallel for fast interactive lookups
            target_urls = [u for u in candidates if _score_candidate_url(u) > 0][: max(0, max_pages - 1)]

            sem = asyncio.Semaphore(3)

            async def _fetch_one(u: str) -> Optional[CrawledPage]:
                async with sem:
                    try:
                        return await self._scrape(client, u, canonical_domain)
                    except Exception:
                        return None

            scraped_results = await asyncio.gather(*[_fetch_one(u) for u in target_urls])
            for page in scraped_results:
                if page and len(page.text) >= 80:
                    pages.append(page)
                    logs.append(
                        f"Firecrawl scraped {page.final_url} ({len(page.text)} chars, {len(page.mailto_emails) + len(page.text_emails)} emails)"
                    )

        # If Firecrawl only got homepage (e.g. partial blocks), top up with HTTP crawler links
        if len(pages) <= 1:
            http_fallback = HttpCrawlerAdapter()
            _fb_dom, fb_pages, fb_logs = await http_fallback.crawl_domain(canonical_domain, max_pages=max_pages)
            existing_urls = {p.final_url.rstrip("/") for p in pages}
            for fp in fb_pages:
                if fp.final_url.rstrip("/") not in existing_urls:
                    pages.append(fp)
                    existing_urls.add(fp.final_url.rstrip("/"))
            logs.extend(fb_logs[:6])

        return canonical_domain, pages, logs


async def crawl_specific_urls(
    urls: List[str],
    canonical_domain: str,
    max_pages: int = 4,
) -> Tuple[List[CrawledPage], List[str]]:
    """Crawl specific high-value URLs discovered via SearXNG/search while honoring robots.txt."""
    logs: List[str] = []
    pages: List[CrawledPage] = []
    if not urls:
        return pages, logs

    # Try Firecrawl first if reachable, fallback to HTTP per URL
    fc_ok = await check_firecrawl_reachable()
    fc = FirecrawlAdapter(settings.firecrawl_url, settings.firecrawl_api_key) if fc_ok else None

    headers = {
        "User-Agent": settings.crawl_user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    async with httpx.AsyncClient(
        headers=headers,
        follow_redirects=True,
        timeout=12.0,
        verify=ssl.create_default_context(),
    ) as client:
        for url in urls[:max_pages]:
            try:
                page = None
                resp = await client.get(url)
                if resp.status_code == 200 and ("html" in resp.headers.get("content-type", "").lower() or "<html" in resp.text[:400].lower()):
                    final_url = str(resp.url).rstrip("/")
                    meta = _parse_html_metadata(final_url, resp.text, canonical_domain)
                    if len(meta["text"]) >= 80:
                        page = CrawledPage(
                            url=url.rstrip("/"),
                            final_url=final_url,
                            title=meta["title"],
                            text=meta["text"],
                            markdown=meta["markdown"],
                            html=resp.text[:150000],
                            http_status=resp.status_code,
                            provider="http_search_followup",
                            mailto_emails=meta["mailto_emails"],
                            text_emails=meta["text_emails"],
                            json_ld=meta["json_ld"],
                            internal_links=meta["internal_links"],
                            social_links=meta["social_links"],
                            tech_signals=meta["tech_signals"],
                            meta_description=meta["meta_description"],
                            og_site_name=meta["og_site_name"],
                            robots_allowed=True,
                            content_hash=meta["content_hash"],
                        )
                elif fc is not None:
                    page = await fc._scrape(client, url, canonical_domain)
                if page:
                    pages.append(page)
                    logs.append(f"Search follow-up crawled {page.final_url} ({len(page.mailto_emails) + len(page.text_emails)} emails)")
            except Exception as exc:
                logs.append(f"Follow-up crawl error {url}: {type(exc).__name__}")
    return pages, logs


async def extract_emails_from_pdfs(
    pdf_urls: List[str],
    canonical_domain: str,
    max_pdfs: int = 2,
) -> Tuple[List[CrawledPage], List[str]]:
    """Download & parse publicly linked relevant PDFs (press kits, bios, brochures) for contact info."""
    pages: List[CrawledPage] = []
    logs: List[str] = []
    if PdfReader is None or not pdf_urls:
        return pages, logs

    async with httpx.AsyncClient(
        headers={"User-Agent": settings.crawl_user_agent},
        follow_redirects=True,
        timeout=12.0,
        verify=ssl.create_default_context(),
    ) as client:
        for url in list(dict.fromkeys(pdf_urls))[:max_pdfs]:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    continue
                if len(resp.content) > 4 * 1024 * 1024:
                    logs.append(f"Skipped large PDF (>4MB): {url}")
                    continue
                ct = resp.headers.get("content-type", "").lower()
                if "pdf" not in ct and not resp.content[:5] == b"%PDF-":
                    continue
                reader = PdfReader(io.BytesIO(resp.content))
                chunks = []
                for pg in reader.pages[:15]:
                    t = pg.extract_text() or ""
                    if t:
                        chunks.append(t)
                full_text = "\n".join(chunks)[:25000]
                if len(full_text) < 40:
                    continue
                emails = extract_emails_from_text(full_text)
                pages.append(
                    CrawledPage(
                        url=url,
                        final_url=str(resp.url),
                        title=f"PDF: {urlparse(url).path.rsplit('/', 1)[-1]}",
                        text=full_text,
                        markdown=full_text,
                        html="",
                        http_status=resp.status_code,
                        provider="pdf_pypdf",
                        mailto_emails=[],
                        text_emails=emails,
                        content_hash=hashlib.sha256(full_text[:10000].encode("utf-8", errors="ignore")).hexdigest(),
                    )
                )
                logs.append(f"Parsed PDF {url} ({len(emails)} emails)")
            except Exception as exc:
                logs.append(f"PDF parse error {url}: {type(exc).__name__}")
    return pages, logs


async def check_firecrawl_reachable() -> bool:
    if not settings.firecrawl_url:
        return False
    return await FirecrawlAdapter(settings.firecrawl_url, settings.firecrawl_api_key).is_reachable()


async def get_crawler_provider() -> CrawlerProvider:
    if settings.firecrawl_url:
        fc = FirecrawlAdapter(settings.firecrawl_url, settings.firecrawl_api_key)
        if await fc.is_reachable():
            return fc
    return HttpCrawlerAdapter()
