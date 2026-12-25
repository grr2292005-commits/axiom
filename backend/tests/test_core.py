import pytest
from app.adapters.domain_utils import (
    detect_email_pattern,
    extract_emails_from_text,
    generate_email_from_pattern,
    infer_department_and_seniority,
    is_role_address,
    normalize_domain,
)
from app.models import Campaign, Company, Email, EmploymentHistory, Person
from app.services.scoring import score_person_for_campaign


def test_normalize_domain_variants():
    assert normalize_domain("https://www.Linear.app/about?ref=1") == "linear.app"
    assert normalize_domain("http://posthog.com/") == "posthog.com"
    assert normalize_domain("cal.com") == "cal.com"
    assert normalize_domain("user@resend.com") == "resend.com"
    assert normalize_domain("domain") == ""
    assert normalize_domain("not a domain") == ""


def test_email_extraction_and_filtering():
    raw = """
    Reach us at hello@acme-studio.io or Maya.Lin [at] acme-studio [dot] io.
    Ignore logo@2x.png, test@example.com, jane.doe@acme-studio.io, and 1234567890abcdef12345678@sentry.io.
    """
    found = extract_emails_from_text(raw)
    assert "hello@acme-studio.io" in found
    assert "maya.lin@acme-studio.io" in found
    assert all("example.com" not in e for e in found)
    assert all("jane.doe" not in e for e in found)
    assert all("sentry.io" not in e for e in found)
    assert all(not e.endswith(".png") for e in found)
    assert is_role_address("hello@acme-studio.io") is True
    assert is_role_address("maya.lin@acme-studio.io") is False


def test_pattern_detection_and_generation():
    assert detect_email_pattern("jane.doe@acme.io", "Jane", "Doe") == "first.last"
    assert detect_email_pattern("jdoe@acme.io", "Jane", "Doe") == "flast"
    assert detect_email_pattern("jane@acme.io", "Jane", "Doe") == "first"
    assert generate_email_from_pattern("first.last", "Alex", "Rivera", "acme.io") == "alex.rivera@acme.io"


def test_campaign_aware_scoring_prioritizes_relevance_over_verified_junior():
    company = Company(
        canonical_domain="acme.io",
        name="Acme Media",
        industry="SaaS / Software",
        description="SaaS video and marketing platform",
    )
    video_camp = Campaign(
        name="Video Editing",
        target_industries=["saas", "media"],
        target_role_keywords=["head of content", "creative director", "founder", "content"],
        target_departments=["Content", "Creative", "Executive"],
        negative_role_keywords=["payroll", "billing"],
        weights_json={"authority": 0.25, "service_relevance": 0.30, "company_fit": 0.20, "evidence_quality": 0.15, "contact_confidence": 0.10},
    )
    dm = Person(full_name="Maya Lin", first_name="Maya", last_name="Lin", normalized_name="maya lin")
    dm_emp = EmploymentHistory(title="Head of Content", department="Content", seniority="department_head", source_id=1, evidence_excerpt="Maya Lin - Head of Content", confidence=0.88)

    junior = Person(full_name="Bob Smith", first_name="Bob", last_name="Smith", normalized_name="bob smith")
    jr_emp = EmploymentHistory(title="Payroll Coordinator", department="Finance / Legal / People", seniority="specialist", source_id=1, evidence_excerpt="Bob Smith - Payroll", confidence=0.88)
    jr_email = Email(address="bob.smith@acme.io", domain="acme.io", classification="discovered", verification_status="valid_looking", contact_confidence=92.0)

    dm_score = score_person_for_campaign(company, dm, dm_emp, [], video_camp)
    jr_score = score_person_for_campaign(company, junior, jr_emp, [jr_email], video_camp)

    assert dm_score["overall_score"] > jr_score["overall_score"]
    assert dm_score["service_relevance_score"] > jr_score["service_relevance_score"]
    assert dm_score["contact_confidence_score"] == 0.0
    assert jr_score["contact_confidence_score"] == 92.0


def test_match_person_query_prioritization():
    from app.main import _match_person_query

    assert _match_person_query("Peer Richelsen", "Peer Richelsen") == ("exact", 100)
    assert _match_person_query("Peer Richelsen", "peer") == ("partial", 75)
    assert _match_person_query("Bailey Pumfleet", "Bailey") == ("partial", 75)
    assert _match_person_query("Tim Glaser", "Someone Else") == (None, 0)


def test_cloudflare_email_decoding():
    from app.adapters.domain_utils import decode_cloudflare_email, extract_cloudflare_emails_from_html

    hex_code = "9cf6f5f0f0dcf8eef6f5f0f0fbeef3efefb2fff3f1"
    assert decode_cloudflare_email(hex_code) == "jill@drjillgross.com"
    html = f'<a href="/cdn-cgi/l/email-protection#{hex_code}">Email</a>'
    assert extract_cloudflare_emails_from_html(html) == ["jill@drjillgross.com"]


def test_role_address_never_high_quality_dm_contact():
    company = Company(canonical_domain="acme.io", name="Acme", industry="SaaS")
    camp = Campaign(
        name="Default",
        target_industries=["saas"],
        target_role_keywords=["founder", "ceo"],
        target_departments=["Executive"],
        negative_role_keywords=[],
        weights_json={"authority": 0.25, "service_relevance": 0.30, "company_fit": 0.20, "evidence_quality": 0.15, "contact_confidence": 0.10},
    )
    person = Person(full_name="Alex Ray", first_name="Alex", last_name="Ray", normalized_name="alex ray")
    emp = EmploymentHistory(title="Founder & CEO", department="Executive", seniority="executive", source_id=1, evidence_excerpt="Alex Ray - CEO", confidence=0.85)
    role_em = Email(address="info@acme.io", domain="acme.io", classification="discovered", is_role_address=True, verification_status="valid_looking", contact_confidence=34.0)
    scored = score_person_for_campaign(company, person, emp, [role_em], camp)
    assert scored["contact_confidence_score"] <= 30.0
    assert "role" in scored["score_breakdown_json"]["contact_confidence"]["reason"].lower()


def test_verifier_disposable_and_invalid_syntax():
    import asyncio
    from app.adapters.verifier import verify_email

    bad = asyncio.run(verify_email("not-an-email"))
    assert bad.final_status == "invalid"
    assert bad.syntax_ok is False

    disp = asyncio.run(verify_email("alice@mailinator.com"))
    assert disp.is_disposable is True
    assert disp.final_status == "risky"


def test_junk_glued_emails_rejected():
    from app.adapters.domain_utils import is_valid_candidate_email

    assert is_valid_candidate_email("brandtlena@acme.comowner") is False
    assert is_valid_candidate_email("responses.support@cal.com") is False
    assert is_valid_candidate_email("questions.hello@linear.app") is False
    assert is_valid_candidate_email("bu@resend.com") is True
    assert is_valid_candidate_email("jill@drjillgross.com") is True


def test_github_corporate_email_filter():
    from app.adapters.github_enrich import _is_corporate_email_for_domain

    assert _is_corporate_email_for_domain("peer@cal.com", "cal.com") is True
    assert _is_corporate_email_for_domain("12345+user@users.noreply.github.com", "cal.com") is False
    assert _is_corporate_email_for_domain("dev@gmail.com", "cal.com") is False
    assert _is_corporate_email_for_domain("other@unrelated.io", "cal.com") is False


def test_search_cache_roundtrip():
    from app.adapters.search import SearchResult, _cache_get, _cache_set

    q = "__axiom_unit_test_cache_query__"
    items = [SearchResult(title="Test", url="https://example.org", snippet="hello", provider="searxng")]
    _cache_set(q, "searxng", items)
    hit = _cache_get(q)
    assert hit is not None
    res, prov = hit
    assert prov == "searxng"
    assert res[0].url == "https://example.org"


def test_pingutil_missing_key_graceful():
    import asyncio
    from app.adapters import pingutil
    from app.config import settings

    old = settings.pingutil_api_key
    settings.pingutil_api_key = ""
    pingutil.clear_pingutil_state()
    try:
        assert pingutil.is_pingutil_configured() is False
        assert asyncio.run(pingutil.verify_with_pingutil("jane@example.org")) is None
    finally:
        settings.pingutil_api_key = old


def test_pingutil_fallback_statuses_and_role_cap(monkeypatch):
    import asyncio
    from app.adapters import pingutil, verifier
    from app.config import settings

    monkeypatch.setattr(settings, "pingutil_api_key", "test-key-never-real")
    monkeypatch.setattr(settings, "pingutil_always_use", False)
    monkeypatch.setattr(verifier, "_resolve_dns_and_mx", lambda _d: (True, True, False, ["aspmx.l.google.com"], True, True, "reject", "v=spf1", ""))
    monkeypatch.setattr(verifier, "_smtp_rcpt_probe", lambda _e, _mx: ("blocked", "unknown", {"reason": "port_25_blocked"}))

    async def fake_valid(_e):
        return pingutil.PingutilResult(
            ok=True, status="valid", reason="mailbox_exists", score=95,
            checks={"syntax": True, "disposable": False, "role_based": False, "has_mx": True, "mailbox": "exists", "catch_all": False},
        )

    async def fake_catch_all(_e):
        return pingutil.PingutilResult(
            ok=True, status="risky", reason="accept_all", score=65,
            checks={"syntax": True, "disposable": False, "role_based": False, "has_mx": True, "catch_all": True},
        )

    async def fake_invalid(_e):
        return pingutil.PingutilResult(
            ok=True, status="invalid", reason="mailbox_not_found", score=5,
            checks={"syntax": True, "disposable": False, "role_based": False, "has_mx": True, "mailbox": "not_found", "catch_all": False},
        )

    async def fake_unknown(_e):
        return pingutil.PingutilResult(
            ok=True, status="unknown", reason="greylisted", score=50,
            checks={"syntax": True, "disposable": False, "role_based": False, "has_mx": True},
        )

    # 1) Valid personal discovered
    monkeypatch.setattr(verifier, "verify_with_pingutil", fake_valid)
    r_valid = asyncio.run(verifier.verify_email("jane@acme.io", "discovered"))
    assert r_valid.final_status == "valid_looking"
    assert r_valid.provider == "pingutil"
    assert r_valid.contact_confidence == 95.0
    assert r_valid.raw_result["pingutil"]["reason"] == "mailbox_exists"

    # 2) Valid role address MUST still be capped <= 32
    r_role = asyncio.run(verifier.verify_email("info@acme.io", "discovered"))
    assert r_role.is_role_address is True
    assert r_role.contact_confidence <= 32.0

    # 3) Catch-all / risky honestly flagged (not valid_looking)
    monkeypatch.setattr(verifier, "verify_with_pingutil", fake_catch_all)
    r_ca = asyncio.run(verifier.verify_email("jane@acme.io", "discovered"))
    assert r_ca.final_status == "catch_all"
    assert r_ca.contact_confidence <= 56.0

    # 4) Invalid overrides blocked SMTP optimistic fallback
    monkeypatch.setattr(verifier, "verify_with_pingutil", fake_invalid)
    r_inv = asyncio.run(verifier.verify_email("bad@acme.io", "inferred"))
    assert r_inv.final_status == "invalid"
    assert r_inv.contact_confidence <= 12.0

    # 5) Unknown stays honest unknown (never marked fully verified)
    monkeypatch.setattr(verifier, "verify_with_pingutil", fake_unknown)
    r_unk = asyncio.run(verifier.verify_email("maybe@acme.io", "discovered"))
    assert r_unk.final_status == "unknown"


def test_strong_local_smtp_not_overwritten_by_pingutil(monkeypatch):
    import asyncio
    from app.adapters import pingutil, verifier
    from app.config import settings

    monkeypatch.setattr(settings, "pingutil_api_key", "test-key-never-real")
    monkeypatch.setattr(settings, "pingutil_always_use", False)
    monkeypatch.setattr(verifier, "_resolve_dns_and_mx", lambda _d: (True, True, False, ["mx.acme.io"], True, True, "reject", "v=spf1", ""))
    monkeypatch.setattr(verifier, "_smtp_rcpt_probe", lambda _e, _mx: ("accepted", "no", {"rcpt_code": 250}))

    called = {"count": 0}

    async def should_not_be_called(_e):
        called["count"] += 1
        return pingutil.PingutilResult(ok=True, status="unknown", score=50)

    monkeypatch.setattr(verifier, "verify_with_pingutil", should_not_be_called)
    res = asyncio.run(verifier.verify_email("jane@acme.io", "discovered"))
    assert res.final_status == "valid_looking"
    assert res.provider == "local_smtp"
    assert called["count"] == 0


def test_pingutil_rate_limit_and_auth_error_handling(monkeypatch):
    import asyncio, httpx
    from app.adapters import pingutil
    from app.config import settings

    pingutil.clear_pingutil_state()
    monkeypatch.setattr(settings, "pingutil_api_key", "test-key-never-real")

    class FakeResp:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
        def json(self):
            return self._body

    class FakeClient:
        resp_queue = []
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, *a, **kw):
            return FakeClient.resp_queue.pop(0)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    # 401 auth error
    FakeClient.resp_queue = [FakeResp(401, {"error": "unauthorized", "message": "Invalid API key"})]
    r401 = asyncio.run(pingutil.verify_with_pingutil("a@acme.io"))
    assert r401.ok is False and r401.error == "auth_error"

    # 429 rate limit activates cooldown
    FakeClient.resp_queue = [FakeResp(429, {"error": "quota_exceeded", "message": "Daily limit reached", "retry_after_seconds": 120})]
    r429 = asyncio.run(pingutil.verify_with_pingutil("b@acme.io"))
    assert r429.ok is False and r429.error == "rate_limited"

    # Subsequent call hits cooldown without touching network
    r_cool = asyncio.run(pingutil.verify_with_pingutil("c@acme.io"))
    assert r_cool.ok is False and r_cool.error == "rate_limited"
    pingutil.clear_pingutil_state()
