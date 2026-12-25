import re
from typing import Optional, Tuple
from urllib.parse import urlparse
import tldextract

_extractor = tldextract.TLDExtract(suffix_list_urls=())

ROLE_LOCAL_PARTS = {
    "info", "hello", "hi", "hey", "contact", "sales", "support", "help", "admin",
    "administrator", "office", "team", "careers", "career", "jobs", "hr", "recruiting",
    "press", "media", "pr", "news", "marketing", "growth", "partners", "partnerships",
    "business", "bizdev", "billing", "accounts", "accounting", "finance", "legal",
    "privacy", "security", "abuse", "postmaster", "webmaster", "noreply", "no-reply",
    "donotreply", "do-not-reply", "enquiries", "inquiries", "general", "mail", "email",
    "orders", "booking", "bookings", "reservations", "service", "services", "feedback",
    "community", "events", "studio", "editorial", "tips", "editors", "newsletter",
    "founders", "leadership", "compliance", "dpo", "gdpr", "trust", "safety",
}

IGNORED_EMAIL_DOMAINS = {
    "example.com", "example.org", "example.net", "yourdomain.com", "domain.com",
    "email.com", "sentry.io", "sentry-next.wixpress.com", "wixpress.com", "wix.com",
    "googleapis.com", "googleusercontent.com", "gstatic.com", "w3.org", "schema.org",
    "cloudflare.com", "github.com", "githubusercontent.com", "npmjs.org", "placeholder.com",
    "test.com", "localhost", "domain.tld", "company.com", "yourcompany.com", "acme.com",
    "mailinator.com", "2x.png", "3x.png", "gravatar.com",
}

IGNORED_LOCAL_SUBSTRINGS = (
    "no-reply", "noreply", "donotreply", "mailer-daemon", "sentry", "webpack",
    "example", "placeholder", "yourname", "firstname", "lastname", "john.doe", "jane.doe",
    "user@", "name@", "test@", "sample",
)

EMAIL_REGEX = re.compile(
    r"(?<![A-Za-z0-9._%+\-/])([A-Za-z0-9][A-Za-z0-9._%+\-]{0,62}@[A-Za-z0-9][A-Za-z0-9.\-]{0,253}\.[A-Za-z]{2,18})(?![A-Za-z0-9.\-])"
)

OBFUSCATED_EMAIL_REGEX = re.compile(
    r"\b([A-Za-z0-9._%+\-]{1,64})\s*(?:\[at\]|\(at\)|\s+at\s+)\s*([A-Za-z0-9.\-]{1,253})\s*(?:\[dot\]|\(dot\)|\s+dot\s+)\s*([A-Za-z]{2,12})\b",
    re.IGNORECASE,
)

STATIC_EXT_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js",
    ".mjs", ".woff", ".woff2", ".ttf", ".pdf", ".mp4", ".mp3", ".zip", ".json",
)


def normalize_domain(raw: str) -> str:
    """Normalize a raw domain, URL, or spreadsheet cell into a clean registrable/host domain."""
    if not raw:
        return ""
    s = raw.strip().strip('"').strip("'").lower()
    if not s:
        return ""
    # Skip obvious headers or comments
    if s in {"domain", "website", "url", "company domain", "company_domain", "site"}:
        return ""
    if " " in s and "http" not in s and "." not in s:
        return ""
    # Strip email prefix if user accidentally pasted an email
    if "@" in s and "://" not in s:
        s = s.split("@", 1)[1]
    if "://" not in s:
        s = "https://" + s
    try:
        parsed = urlparse(s)
        host = (parsed.hostname or "").lower().strip(".")
    except Exception:
        return ""
    if not host or "." not in host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    ext = _extractor(host)
    if not ext.suffix or not ext.domain:
        return ""
    # Reject raw IP-like strings or bogus TLDs
    if any(ch in host for ch in " <>\t\n\r/\\"):
        return ""
    return f"{ext.domain}.{ext.suffix}".lower()


def extract_domain_from_url(url: str) -> str:
    return normalize_domain(url)


def is_valid_candidate_email(email: str) -> bool:
    if not email:
        return False
    e = email.strip().lower().strip(".,;:!?()[]<>\"'")
    if "@" not in e or len(e) > 254:
        return False
    local, domain = e.split("@", 1)
    if not local or not domain or "." not in domain:
        return False
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    if domain.endswith(STATIC_EXT_SUFFIXES):
        return False
    if any(domain == d or domain.endswith("." + d) for d in IGNORED_EMAIL_DOMAINS):
        return False
    if any(sub in e for sub in IGNORED_LOCAL_SUBSTRINGS):
        return False
    # Reject glued TLD artifacts like "brandtlena@acme.comowner" or "foo@bar.comcontact"
    tld = domain.rsplit(".", 1)[-1]
    if any(tld.startswith(prefix) and len(tld) > len(prefix) for prefix in ("com", "org", "net", "edu", "gov")):
        return False
    # Reject sentence-glued false positives like "questions.hello@linear.app" or "responses.support@cal.com"
    if "." in local:
        parts_l = local.split(".")
        if len(parts_l) == 2 and parts_l[0] in {
            "questions", "responses", "email", "contact", "write", "reach", "send",
            "mail", "at", "via", "for", "more", "visit", "see", "help", "try",
        } and parts_l[1] in ROLE_LOCAL_PARTS:
            return False
    # Filter obvious hash/uuid/asset strings (e.g., hex-only 20+ chars)
    if re.fullmatch(r"[0-9a-f]{16,}", local):
        return False
    if re.fullmatch(r"[\d.\-+]+", local):
        return False
    return True


def is_role_address(email: str) -> bool:
    if "@" not in email:
        return False
    local = email.split("@", 1)[0].lower().strip()
    if local in ROLE_LOCAL_PARTS:
        return True
    # Common numbered/hyphenated variants like sales-team, info2, press-enquiries
    base = re.split(r"[\d._\-+]", local)[0]
    return base in ROLE_LOCAL_PARTS and len(local) <= 18


def decode_cloudflare_email(hex_str: str) -> Optional[str]:
    """Decode Cloudflare email-protection XOR hex string into the public email address."""
    try:
        clean = (hex_str or "").strip()
        if len(clean) < 6 or len(clean) % 2 != 0:
            return None
        raw = bytes.fromhex(clean)
        key = raw[0]
        decoded = bytes(b ^ key for b in raw[1:]).decode("utf-8", errors="ignore").strip().lower()
        return decoded if is_valid_candidate_email(decoded) else None
    except Exception:
        return None


def extract_cloudflare_emails_from_html(html: str) -> list[str]:
    """Extract Cloudflare-obfuscated public emails from data-cfemail or /cdn-cgi/l/email-protection#."""
    if not html or ("cfemail" not in html and "email-protection" not in html):
        return []
    found: list[str] = []
    seen = set()
    for pat in (
        r'data-cfemail=["\']([0-9a-fA-F]{6,})["\']',
        r'/cdn-cgi/l/email-protection#([0-9a-fA-F]{6,})',
    ):
        for hx in re.findall(pat, html):
            dec = decode_cloudflare_email(hx)
            if dec and dec not in seen:
                seen.add(dec)
                found.append(dec)
    return found


def extract_emails_from_text(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen = set()
    for match in EMAIL_REGEX.findall(text):
        e = match.strip().lower().strip(".,;:!?()[]<>\"'")
        if e not in seen and is_valid_candidate_email(e):
            seen.add(e)
            found.append(e)
    for local, dom, tld in OBFUSCATED_EMAIL_REGEX.findall(text):
        e = f"{local.strip()}@{dom.strip()}.{tld.strip()}".lower()
        if e not in seen and is_valid_candidate_email(e):
            seen.add(e)
            found.append(e)
    return found


def split_person_name(full_name: str) -> Tuple[str, str]:
    clean = re.sub(r"\s+", " ", (full_name or "").strip())
    # Strip leading honorifics for email pattern matching
    clean = re.sub(r"^(?:Dr\.?|Prof\.?|Mr\.?|Mrs\.?|Ms\.?|Rev\.?)\s+", "", clean, flags=re.IGNORECASE).strip()
    # Strip trailing credentials/titles accidentally attached
    clean = re.sub(
        r",?\s*\b(Ph\.?D\.?|Psy\.?D\.?|M\.?D\.?|D\.?O\.?|D\.?D\.?S\.?|M\.?B\.?A\.?|C\.?P\.?A\.?|Esq\.?|LMFT|LCSW|LPC|RN|NP|Jr\.?|Sr\.?|II|III|IV)\b\.?$",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    parts = [p for p in clean.split(" ") if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1]


def normalize_person_name(full_name: str) -> str:
    clean = re.sub(r"^(?:dr\.?|prof\.?|mr\.?|mrs\.?|ms\.?)\s+", "", (full_name or "").strip(), flags=re.I)
    clean = re.sub(r",?\s*\b(ph\.?d\.?|psy\.?d\.?|m\.?d\.?|d\.?o\.?|d\.?d\.?s\.?|m\.?b\.?a\.?|c\.?p\.?a\.?|esq\.?|lmft|lcsw|lpc)\b\.?$", "", clean, flags=re.I)
    clean = re.sub(r"[^a-z\s\-']", "", clean.lower())
    return re.sub(r"\s+", " ", clean).strip()


def infer_department_and_seniority(title: str) -> Tuple[str, str]:
    t = (title or "").lower()

    # Seniority
    if any(k in t for k in [
        "co-founder", "cofounder", "founder", "chief executive", "ceo", "chief operating",
        "coo", "chief marketing", "cmo", "chief technology", "cto", "chief creative", "cco",
        "chief product", "cpo", "chief revenue", "cro", "chief financial", "cfo",
        "president", "owner", "managing director", "managing partner", "partner", "chairman",
    ]):
        seniority = "executive"
    elif any(k in t for k in [
        "vp ", "vp,", "vice president", "svp", "evp", "head of", "director", "gm", "general manager",
    ]):
        seniority = "department_head"
    elif any(k in t for k in [
        "manager", "lead", "principal", "executive producer", "senior producer", "team lead",
    ]):
        seniority = "manager"
    elif any(k in t for k in [
        "producer", "editor", "designer", "engineer", "developer", "specialist", "strategist",
        "coordinator", "analyst", "marketer", "writer", "architect", "consultant", "associate",
        "representative", "ae", "account executive", "sdr", "creator", "videographer", "animator",
    ]):
        seniority = "specialist"
    else:
        seniority = "unknown"

    # Department
    if any(k in t for k in ["founder", "ceo", "president", "owner", "managing director", "managing partner", "general manager", "co-founder", "cofounder"]):
        dept = "Executive"
    elif any(k in t for k in ["video", "film", "motion", "vfx", "animation", "production", "producer", "studio", "post-production"]):
        dept = "Production"
    elif any(k in t for k in ["creative", "art director", "design", "ux", "ui", "brand"]):
        dept = "Creative"
    elif any(k in t for k in ["content", "editorial", "social media", "youtube", "podcast", "community", "communications", "pr ", "public relations", "press", "media"]):
        dept = "Content"
    elif any(k in t for k in ["marketing", "growth", "demand", "seo", "acquisition", "cmo", "lifecycle", "performance"]):
        dept = "Marketing"
    elif any(k in t for k in ["sales", "revenue", "business development", "partnerships", "account executive", "cro", "commercial"]):
        dept = "Sales & Partnerships"
    elif any(k in t for k in ["operation", "coo", "revops", "bizops", "chief of staff", "program manager", "project manager"]):
        dept = "Operations"
    elif any(k in t for k in ["engineer", "developer", "cto", "software", "platform", "infrastructure", "devops", "security", "data", "ai", "ml", "tech"]):
        dept = "Engineering"
    elif any(k in t for k in ["product", "cpo"]):
        dept = "Product"
    elif any(k in t for k in ["finance", "cfo", "accounting", "billing", "legal", "counsel", "hr", "people", "talent", "recruiting"]):
        dept = "Finance / Legal / People"
    else:
        dept = "Other"

    return dept, seniority


def clean_domain_for_pattern(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def detect_email_pattern(email: str, first_name: str, last_name: str) -> Optional[str]:
    if "@" not in email or not first_name:
        return None
    local = email.split("@", 1)[0].lower().strip()
    f = clean_domain_for_pattern(first_name)
    l = clean_domain_for_pattern(last_name)
    if not f:
        return None
    if l:
        fi = f[0]
        li = l[0]
        if local == f"{f}.{l}":
            return "first.last"
        if local == f"{f}_{l}":
            return "first_last"
        if local == f"{f}-{l}":
            return "first-last"
        if local == f"{f}{l}":
            return "firstlast"
        if local == f"{fi}{l}":
            return "flast"
        if local == f"{fi}.{l}":
            return "f.last"
        if local == f"{f}{li}":
            return "firstl"
        if local == f"{f}.{li}":
            return "first.l"
        if local == l:
            return "last"
        if local == f"{l}.{f}":
            return "last.first"
    if local == f:
        return "first"
    return None


def generate_email_from_pattern(pattern: str, first_name: str, last_name: str, domain: str) -> Optional[str]:
    f = clean_domain_for_pattern(first_name)
    l = clean_domain_for_pattern(last_name)
    if not f or not domain:
        return None
    mapping = {
        "first": f,
        "first.last": f"{f}.{l}" if l else None,
        "first_last": f"{f}_{l}" if l else None,
        "first-last": f"{f}-{l}" if l else None,
        "firstlast": f"{f}{l}" if l else None,
        "flast": f"{f[0]}{l}" if l else None,
        "f.last": f"{f[0]}.{l}" if l else None,
        "firstl": f"{f}{l[0]}" if l else None,
        "first.l": f"{f}.{l[0]}" if l else None,
        "last": l if l else None,
        "last.first": f"{l}.{f}" if l else None,
    }
    local = mapping.get(pattern)
    if not local:
        return None
    candidate = f"{local}@{domain.lower()}"
    return candidate if is_valid_candidate_email(candidate) else None
