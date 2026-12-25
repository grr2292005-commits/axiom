from __future__ import annotations

import asyncio
import random
import re
import smtplib
import string
import time
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import dns.resolver

from app.adapters.domain_utils import is_role_address
from app.adapters.pingutil import is_pingutil_configured, verify_with_pingutil
from app.config import settings

# Curated disposable/temporary email domains (versioned locally)
DISPOSABLE_DOMAINS = {
    "mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com",
    "temp-mail.org", "throwawaymail.com", "yopmail.com", "trashmail.com",
    "getnada.com", "maildrop.cc", "sharklasers.com", "dispostable.com",
    "fakeinbox.com", "mintemail.com", "mohmal.com", "emailondeck.com",
    "guerrillamailblock.com", "grr.la", "pokemail.net", "spam4.me",
    "mailnesia.com", "tempail.com", "mytemp.email", "burnermail.io",
    "mailcatch.com", "spamgourmet.com", "guerrillamail.info", "guerrillamail.net",
    "guerrillamail.org", "guerrillamail.de", "yopmail.fr", "yopmail.net",
    "cool.fr.nf", "jetable.fr.nf", "nospam.ze.tc", "nomail.xl.cx", "mega.zik.dj",
    "speed.1s.fr", "courriel.fr.nf", "moncourrier.fr.nf", "monemail.fr.nf",
    "tempinbox.com", "mail-temporaire.fr", "inboxkitten.com", "mailsac.com",
    "tmpmail.org", "tmpmail.net", "throwaway.email", "spambox.us", "trashmail.net",
    "trashmail.me", "trashmail.org", "trashmail.at", "disposablemail.com",
    "10minutemail.net", "10minemail.com", "20minutemail.com", "33mail.com",
    "anonbox.net", "binkmail.com", "bobmail.info", "bugmenot.com", "deadaddress.com",
    "discard.email", "discardmail.com", "dodgeit.com", "e4ward.com", "emailias.com",
    "emailsensei.com", "emailtemporanea.net", "eyepaste.com", "fakemailgenerator.com",
    "filzmail.com", "getairmail.com", "gishpuppy.com", "harakirimail.com",
    "incognitomail.com", "incognitomail.org", "instant-mail.de", "kasmail.com",
    "mail-temp.com", "mailbidon.com", "maileater.com", "mailexpire.com", "mailfreeonline.com",
    "mailin8r.com", "mailme.lv", "mailnull.com", "mailshell.com", "mailtemp.info",
    "mailzilla.com", "mt2015.com", "nada.email", "nowmymail.com", "oneoffemail.com",
    "pjjkp.com", "proxymail.eu", "rcpt.at", "recode.me", "rtrtr.com", "saynotospams.com",
    "selfdestructingmail.com", "sendspamhere.com", "shortmail.net", "sneakemail.com",
    "sogetthis.com", "spamavert.com", "spamfree24.org", "spamherelots.com", "spaml.com",
    "temp-mail.io", "tempemail.net", "tempomail.fr", "temporarily.de", "thankyou2010.com",
    "tmailinator.com", "wegwerfmail.de", "wegwerfmail.net", "wh4f.org", "zehnminuten.de",
}

SYNTAX_REGEX = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._%+\-]{0,62}@[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,18}$"
)

_PORT25_BLOCKED_UNTIL: float = 0.0
_DOMAIN_PROBE_CACHE: Dict[str, Tuple[str, float]] = {}
_DOMAIN_DNS_CACHE: Dict[str, Tuple[tuple, float]] = {}


@dataclass
class VerificationResult:
    syntax_ok: bool
    dns_ok: bool
    mx_ok: bool
    mx_records: List[str] = field(default_factory=list)
    mail_provider: str = ""
    is_disposable: bool = False
    is_role_address: bool = False
    smtp_status: str = "skipped"  # accepted|rejected|greylisted|blocked|skipped|error
    catch_all_status: str = "not_checked"  # yes|no|unknown|not_checked
    external_status: str = ""
    final_status: str = "unknown"  # valid_looking|invalid|risky|catch_all|unknown
    contact_confidence: float = 0.0
    provider: str = "axiom_laptop_verifier_v3"
    raw_result: Dict = field(default_factory=dict)


def _detect_mail_provider(mx_hosts: List[str]) -> str:
    joined = " ".join(mx_hosts).lower()
    if any(k in joined for k in ("aspmx.l.google.com", "googlemail.com", "google.com")):
        return "Google Workspace"
    if any(k in joined for k in ("protection.outlook.com", "mail.outlook.com", "microsoft")):
        return "Microsoft 365"
    if "zoho" in joined:
        return "Zoho Mail"
    if "protonmail" in joined or "proton.ch" in joined:
        return "Proton Mail"
    if "mimecast" in joined:
        return "Mimecast"
    if "barracuda" in joined:
        return "Barracuda"
    if "pphosted" in joined or "proofpoint" in joined:
        return "Proofpoint"
    if "fastmail" in joined or "messagingengine" in joined:
        return "Fastmail"
    if "improvmx" in joined:
        return "ImprovMX"
    if "cloudflare" in joined:
        return "Cloudflare Email Routing"
    if "amazonses" in joined:
        return "Amazon SES"
    if "mailgun" in joined:
        return "Mailgun"
    if "sendgrid" in joined:
        return "SendGrid"
    if "forwardemail" in joined:
        return "Forward Email"
    return "Custom / Other" if mx_hosts else ""


def _resolve_dns_and_mx(domain: str) -> tuple[bool, bool, bool, List[str], bool, bool, str, str, str]:
    """Return (dns_ok, mx_ok, is_null_mx, mx_records, has_spf, has_dmarc, dmarc_policy, spf_summary, note)."""
    cached = _DOMAIN_DNS_CACHE.get(domain)
    if cached and (time.time() - cached[1]) < 600:
        return cached[0]

    resolver = dns.resolver.Resolver()
    resolver.lifetime = settings.dns_timeout_seconds
    resolver.timeout = settings.dns_timeout_seconds

    dns_ok = False
    mx_ok = False
    is_null_mx = False
    mx_records: List[str] = []
    has_spf = False
    has_dmarc = False
    dmarc_policy = ""
    spf_summary = ""
    note = ""

    try:
        mx_ans = resolver.resolve(domain, "MX")
        sorted_mx = sorted(mx_ans, key=lambda r: int(r.preference))
        if len(sorted_mx) == 1 and str(sorted_mx[0].exchange).strip() == "." and int(sorted_mx[0].preference) == 0:
            is_null_mx = True
            dns_ok = True
            mx_ok = False
            note = "RFC 7505 Null MX (domain explicitly accepts no email)"
        else:
            mx_records = [str(r.exchange).rstrip(".").lower() for r in sorted_mx if str(r.exchange).rstrip(".")]
            if mx_records:
                mx_ok = True
                dns_ok = True
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers, dns.exception.Timeout) as exc:
        note = type(exc).__name__
    except Exception as exc:
        note = f"MX:{type(exc).__name__}"

    if not dns_ok and not is_null_mx:
        for rtype in ("A", "AAAA"):
            try:
                ans = resolver.resolve(domain, rtype)
                if ans:
                    dns_ok = True
                    break
            except Exception:
                continue

    if dns_ok and not is_null_mx:
        try:
            for r in resolver.resolve(domain, "TXT"):
                txt = "".join(
                    part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                    for part in r.strings
                )
                if txt.lower().startswith("v=spf1"):
                    has_spf = True
                    spf_summary = txt[:160]
                    break
        except Exception:
            pass
        try:
            for r in resolver.resolve(f"_dmarc.{domain}", "TXT"):
                txt = "".join(
                    part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                    for part in r.strings
                )
                if txt.lower().startswith("v=dmarc1"):
                    has_dmarc = True
                    pm = re.search(r"\bp=([a-zA-Z]+)", txt)
                    dmarc_policy = pm.group(1).lower() if pm else ""
                    break
        except Exception:
            pass

    result = (dns_ok, mx_ok, is_null_mx, mx_records, has_spf, has_dmarc, dmarc_policy, spf_summary, note)
    _DOMAIN_DNS_CACHE[domain] = (result, time.time())
    return result


def _smtp_rcpt_probe(email: str, mx_hosts: List[str]) -> tuple[str, str, dict]:
    """Conservative RCPT TO probe WITHOUT sending mail. Short-circuits quickly if port 25 is blocked."""
    global _PORT25_BLOCKED_UNTIL
    now = time.time()
    if now < _PORT25_BLOCKED_UNTIL:
        return "blocked", "unknown", {
            "reason": "outbound_port_25_blocked",
            "note": "Port 25 blocked on this laptop/ISP; relying on DNS/MX/SPF/DMARC signals.",
        }

    domain = email.split("@", 1)[1]
    raw: dict = {"mx_tried": []}
    timeout = min(max(3, settings.smtp_timeout_seconds), 5)
    random_local = "axiom-probe-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=11))
    fake_email = f"{random_local}@{domain}"

    for mx_host in mx_hosts[:2]:
        raw["mx_tried"].append(mx_host)
        try:
            with smtplib.SMTP(mx_host, 25, timeout=timeout) as smtp:
                smtp.ehlo("axiom.local")
                mail_code, _ = smtp.mail(settings.smtp_from_address)
                raw["mail_code"] = mail_code
                if mail_code >= 400:
                    return "blocked", "unknown", raw

                cached = _DOMAIN_PROBE_CACHE.get(domain)
                if cached and (now - cached[1]) < 600:
                    catch_all = cached[0]
                    raw["catch_all_cached"] = True
                else:
                    fake_code, _ = smtp.rcpt(fake_email)
                    raw["catch_all_probe_code"] = fake_code
                    if fake_code in (250, 251):
                        catch_all = "yes"
                    elif fake_code in (550, 551, 553, 554):
                        catch_all = "no"
                    else:
                        catch_all = "unknown"
                    _DOMAIN_PROBE_CACHE[domain] = (catch_all, now)

                try:
                    smtp.rset()
                    smtp.mail(settings.smtp_from_address)
                except Exception:
                    pass

                code, msg = smtp.rcpt(email)
                raw["rcpt_code"] = code
                raw["rcpt_msg"] = msg.decode("utf-8", errors="ignore")[:200] if isinstance(msg, bytes) else str(msg)[:200]

                if code in (250, 251):
                    return "accepted", catch_all, raw
                if code in (550, 551, 553, 554):
                    return "rejected", catch_all, raw
                if code in (450, 451, 452):
                    return "greylisted", catch_all, raw
                return "unknown", catch_all, raw
        except (TimeoutError, ConnectionRefusedError, OSError) as exc:
            raw["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
            _PORT25_BLOCKED_UNTIL = time.time() + 1800  # 30 min fast-skip on laptop networks
            return "blocked", "unknown", raw
        except smtplib.SMTPException as exc:
            raw["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
            continue

    return "blocked", "unknown", raw


async def verify_email(email: str, classification: str = "discovered") -> VerificationResult:
    """Axiom Laptop-Grade Verification: maximizes non-port-25 deliverability signals with full honesty."""
    addr = (email or "").strip().lower()
    syntax_ok = bool(SYNTAX_REGEX.match(addr)) and len(addr) <= 254 and ".." not in addr.split("@")[0]

    verified_checks: List[str] = ["Syntax"]
    unverified_checks: List[str] = []

    if not syntax_ok:
        return VerificationResult(
            syntax_ok=False,
            dns_ok=False,
            mx_ok=False,
            final_status="invalid",
            contact_confidence=0.0,
            raw_result={
                "verified_checks": verified_checks,
                "unverified_checks": ["DNS", "MX", "SMTP", "Catch-all"],
                "limitation": "Address failed RFC syntax validation.",
            },
        )

    domain = addr.split("@", 1)[1]
    disposable = domain in DISPOSABLE_DOMAINS
    role_addr = is_role_address(addr)
    verified_checks.extend(["Disposable list", "Role-address check"])

    (
        dns_ok,
        mx_ok,
        is_null_mx,
        mx_records,
        has_spf,
        has_dmarc,
        dmarc_policy,
        spf_summary,
        dns_note,
    ) = await asyncio.to_thread(_resolve_dns_and_mx, domain)
    mail_provider = _detect_mail_provider(mx_records)

    verified_checks.extend(["DNS resolution", "MX / Null-MX"])
    if has_spf:
        verified_checks.append("SPF record")
    if has_dmarc:
        verified_checks.append(f"DMARC ({dmarc_policy or 'present'})")

    smtp_status = "skipped"
    catch_all_status = "not_checked"
    smtp_raw: dict = {"enabled": settings.enable_smtp_probe}

    if settings.enable_smtp_probe and mx_ok and not disposable and not is_null_mx:
        if time.time() >= _PORT25_BLOCKED_UNTIL:
            await asyncio.sleep(max(0.2, min(settings.smtp_delay_seconds, 0.8)))
        smtp_status, catch_all_status, smtp_raw = await asyncio.to_thread(_smtp_rcpt_probe, addr, mx_records)
        if smtp_status in ("accepted", "rejected", "greylisted"):
            verified_checks.append("SMTP RCPT TO")
        if catch_all_status in ("yes", "no"):
            verified_checks.append("Catch-all probe")

    if smtp_status in ("skipped", "blocked", "unknown"):
        unverified_checks.append("SMTP mailbox probe (port 25 blocked on this laptop)")
        unverified_checks.append("Live catch-all detection (requires port 25)")

    # Determine if local SMTP already produced strong, definitive mailbox evidence
    strong_local_evidence = (
        (smtp_status == "accepted" and catch_all_status == "no")
        or smtp_status == "rejected"
        or is_null_mx
        or not dns_ok
    )

    # Smart Pingutil fallback: run when local SMTP is blocked/skipped/inconclusive,
    # OR when user explicitly enables PINGUTIL_ALWAYS_USE=true.
    pingutil_res = None
    external_status = ""
    pingutil_payload: Dict = {}
    should_call_pingutil = is_pingutil_configured() and not is_null_mx and dns_ok and (
        settings.pingutil_always_use or not strong_local_evidence
    )
    if should_call_pingutil:
        pingutil_res = await verify_with_pingutil(addr)
        if pingutil_res is not None:
            if pingutil_res.ok:
                external_status = f"pingutil:{pingutil_res.status}"
                pingutil_payload = {
                    "ok": True,
                    "source": "pingutil",
                    "status": pingutil_res.status,
                    "reason": pingutil_res.reason,
                    "score": pingutil_res.score,
                    "did_you_mean": pingutil_res.did_you_mean,
                    "checks": pingutil_res.checks,
                    "mx_host": pingutil_res.mx_host,
                    "smtp": pingutil_res.smtp,
                    "cached": pingutil_res.cached,
                    "checked_at": pingutil_res.checked_at,
                }
                # Enrich disposable / role flags conservatively (OR — never erase a local flag)
                if pingutil_res.checks.get("disposable"):
                    disposable = True
                if pingutil_res.checks.get("role_based"):
                    role_addr = True
                if pingutil_res.checks.get("catch_all") is True:
                    catch_all_status = "yes"
                elif pingutil_res.checks.get("catch_all") is False and catch_all_status in ("not_checked", "unknown"):
                    catch_all_status = "no"
                verified_checks.append(f"Pingutil ({pingutil_res.status})")
                # Remove port-25 unverified notes only if Pingutil actually performed a mailbox/catch-all check
                mb = str(pingutil_res.checks.get("mailbox") or "").lower()
                if mb in ("exists", "not_found", "rejected", "invalid") or pingutil_res.status in ("valid", "invalid"):
                    unverified_checks = [u for u in unverified_checks if "SMTP mailbox probe" not in u]
                if isinstance(pingutil_res.checks.get("catch_all"), bool):
                    unverified_checks = [u for u in unverified_checks if "catch-all" not in u.lower()]
            else:
                external_status = f"pingutil_error:{pingutil_res.error}"
                pingutil_payload = {
                    "ok": False,
                    "source": "pingutil",
                    "error": pingutil_res.error,
                    "error_message": pingutil_res.error_message,
                }

    # Determine honest final status, deliverability score, and verification_source
    verification_source = "local_dns"
    limitation = ""
    if is_null_mx:
        final_status = "invalid"
        score = 0.0
        verification_source = "local_dns"
        limitation = "Domain publishes RFC 7505 Null MX and explicitly accepts no email."
    elif disposable:
        final_status = "risky"
        score = 16.0
        verification_source = "pingutil" if (pingutil_res and pingutil_res.ok and pingutil_res.checks.get("disposable")) else "local_dns"
        limitation = "Temporary / disposable email domain detected."
    elif not dns_ok:
        final_status = "invalid"
        score = 4.0
        verification_source = "local_dns"
        limitation = f"Domain failed DNS resolution ({dns_note or 'NXDOMAIN'})."
    elif not mx_ok and not (pingutil_res and pingutil_res.ok and pingutil_res.checks.get("has_mx")):
        final_status = "risky"
        score = 22.0
        verification_source = "local_dns"
        limitation = "Domain resolves, but has no MX mail-routing records."
    elif smtp_status == "rejected":
        # Strong local SMTP rejection is never overwritten by Pingutil
        final_status = "invalid"
        score = 8.0
        verification_source = "local_smtp+pingutil" if (pingutil_res and pingutil_res.ok) else "local_smtp"
        limitation = "Local mail server explicitly rejected RCPT TO for this address."
    elif smtp_status == "accepted" and catch_all_status == "no" and not (pingutil_res and pingutil_res.ok and pingutil_res.status == "invalid"):
        # Strong local SMTP acceptance on non-catch-all server takes precedence
        final_status = "valid_looking"
        score = 92.0
        if has_spf:
            score += 2.0
        if has_dmarc:
            score += 2.0
        verification_source = "local_smtp+pingutil" if (pingutil_res and pingutil_res.ok) else "local_smtp"
        limitation = "Confirmed by live local SMTP RCPT TO (no mail sent) on a non-catch-all server."
    elif pingutil_res is not None and pingutil_res.ok:
        # Use Pingutil's verdict as the primary fallback signal (honestly preserving risky/unknown!)
        verification_source = "pingutil"
        p_score = float(pingutil_res.score) if pingutil_res.score is not None else 50.0
        p_reason = pingutil_res.reason or pingutil_res.status
        if pingutil_res.status == "invalid":
            final_status = "invalid"
            score = min(12.0, p_score)
            limitation = f"Pingutil flagged address as invalid ({p_reason})."
        elif pingutil_res.checks.get("catch_all") is True or "accept_all" in p_reason or "catch_all" in p_reason:
            final_status = "catch_all"
            score = min(56.0, p_score)
            limitation = f"Pingutil detected catch-all / risky domain ({p_reason}); individual mailbox cannot be guaranteed."
        elif pingutil_res.status == "risky":
            final_status = "risky"
            score = min(55.0, p_score)
            limitation = f"Pingutil marked address as risky ({p_reason})."
        elif pingutil_res.status == "valid":
            final_status = "valid_looking"
            score = max(72.0, min(96.0, p_score)) if classification == "discovered" else min(86.0, p_score)
            limitation = f"Verified via Pingutil ({p_reason}, score {pingutil_res.score})."
        else:
            # Never pretend 'unknown' from Pingutil is fully verified!
            final_status = "unknown"
            score = min(52.0, p_score)
            limitation = f"Pingutil returned inconclusive status ({p_reason})."
    elif catch_all_status == "yes":
        final_status = "catch_all"
        score = 54.0
        verification_source = "local_smtp"
        limitation = "Domain is catch-all — individual mailbox existence cannot be verified via SMTP."
    elif smtp_status in ("greylisted", "unknown"):
        final_status = "unknown"
        score = 50.0
        verification_source = "local_smtp"
        limitation = f"Local mail server returned inconclusive SMTP status ({smtp_status}); retry later or configure PINGUTIL_API_KEY."
    else:
        # Honest laptop-mode scoring (no port 25, no Pingutil key configured)
        final_status = "valid_looking"
        score = 58.0 if classification == "discovered" else 38.0
        if mx_ok:
            score += 10.0
        if mail_provider in ("Google Workspace", "Microsoft 365", "Proton Mail", "Fastmail", "Zoho Mail", "Mimecast", "Proofpoint"):
            score += 6.0
        if has_spf:
            score += 4.0
        if has_dmarc:
            score += 5.0 if dmarc_policy in ("reject", "quarantine") else 3.0
        if len(mx_records) >= 2:
            score += 2.0
        verification_source = "local_dns"
        limitation = "Domain mail infrastructure verified (MX/DNS/SPF/DMARC), but outbound port 25 is blocked on this network — configure PINGUTIL_API_KEY for external mailbox probing."
        if pingutil_res is not None and not pingutil_res.ok:
            limitation += f" (Pingutil fallback failed: {pingutil_res.error_message})"

    # Strict Axiom honesty rules (always apply regardless of source!)
    if classification == "inferred" and not (
        (smtp_status == "accepted" and catch_all_status == "no")
        or (pingutil_res and pingutil_res.ok and pingutil_res.status == "valid" and pingutil_res.checks.get("catch_all") is not True)
    ):
        score = min(score, 58.0)
    if role_addr:
        score = min(score, 32.0)

    raw_result = {
        "verification_source": verification_source,
        "dns_note": dns_note,
        "null_mx": is_null_mx,
        "mx_count": len(mx_records),
        "mail_provider": mail_provider,
        "has_spf": has_spf,
        "spf_summary": spf_summary,
        "has_dmarc": has_dmarc,
        "dmarc_policy": dmarc_policy,
        "verified_checks": verified_checks,
        "unverified_checks": unverified_checks,
        "disposable_list_version": "axiom-curated-2026-12 (105+ domains)",
        "smtp": smtp_raw,
        "pingutil": pingutil_payload or None,
        "limitation": limitation,
        "classification_at_check": classification,
    }

    return VerificationResult(
        syntax_ok=syntax_ok,
        dns_ok=dns_ok,
        mx_ok=mx_ok,
        mx_records=mx_records[:10],
        mail_provider=mail_provider,
        is_disposable=disposable,
        is_role_address=role_addr,
        smtp_status=smtp_status,
        catch_all_status=catch_all_status,
        external_status=external_status,
        final_status=final_status,
        contact_confidence=round(min(100.0, max(0.0, score)), 1),
        provider=verification_source,
        raw_result=raw_result,
    )
