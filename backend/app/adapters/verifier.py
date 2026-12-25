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
from app.config import settings

# Expanded curated list of common disposable/temporary email domains (versioned locally)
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

# Short-lived cache when outbound TCP port 25 is blocked on the host network (prevents stalling batches)
_PORT25_BLOCKED_UNTIL: float = 0.0
_DOMAIN_PROBE_CACHE: Dict[str, Tuple[str, str, float]] = {}  # domain -> (catch_all_status, note, ts)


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
    provider: str = "axiom_verifier_v2"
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


def _resolve_dns_and_mx(domain: str) -> tuple[bool, bool, bool, List[str], bool, bool, str]:
    """Return (dns_ok, mx_ok, is_null_mx, mx_records, has_spf, has_dmarc, note)."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = settings.dns_timeout_seconds
    resolver.timeout = settings.dns_timeout_seconds

    dns_ok = False
    mx_ok = False
    is_null_mx = False
    mx_records: List[str] = []
    has_spf = False
    has_dmarc = False
    note = ""

    try:
        mx_ans = resolver.resolve(domain, "MX")
        sorted_mx = sorted(mx_ans, key=lambda r: int(r.preference))
        # RFC 7505 Null MX check: single MX record pointing to "." with preference 0 means domain accepts NO mail
        if len(sorted_mx) == 1 and str(sorted_mx[0].exchange).strip() == "." and int(sorted_mx[0].preference) == 0:
            is_null_mx = True
            dns_ok = True
            mx_ok = False
            note = "RFC 7505 Null MX (domain explicitly rejects all email)"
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

    # SPF / DMARC TXT signals (bonus domain deliverability & legitimacy indicators)
    if dns_ok and not is_null_mx:
        try:
            for r in resolver.resolve(domain, "TXT"):
                txt = "".join(part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part) for part in r.strings)
                if txt.lower().startswith("v=spf1"):
                    has_spf = True
                    break
        except Exception:
            pass
        try:
            for r in resolver.resolve(f"_dmarc.{domain}", "TXT"):
                txt = "".join(part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part) for part in r.strings)
                if txt.lower().startswith("v=dmarc1"):
                    has_dmarc = True
                    break
        except Exception:
            pass

    return dns_ok, mx_ok, is_null_mx, mx_records, has_spf, has_dmarc, note


def _smtp_rcpt_probe(email: str, mx_hosts: List[str]) -> tuple[str, str, dict]:
    """Conservative RCPT TO probe WITHOUT sending mail (never issues DATA) + catch-all detection."""
    global _PORT25_BLOCKED_UNTIL
    now = time.time()
    if now < _PORT25_BLOCKED_UNTIL:
        return "blocked", "unknown", {
            "reason": "outbound_port_25_blocked",
            "note": "Outbound TCP port 25 is blocked on this host/ISP; MX records validated, individual mailbox unconfirmed.",
        }

    domain = email.split("@", 1)[1]
    raw: dict = {"mx_tried": []}
    timeout = min(max(3, settings.smtp_timeout_seconds), 6)

    random_local = "axiom-probe-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=11))
    fake_email = f"{random_local}@{domain}"

    for mx_host in mx_hosts[:2]:
        raw["mx_tried"].append(mx_host)
        try:
            with smtplib.SMTP(mx_host, 25, timeout=timeout) as smtp:
                smtp.ehlo("axiom.local")
                mail_code, _mail_msg = smtp.mail(settings.smtp_from_address)
                raw["mail_code"] = mail_code
                if mail_code >= 400:
                    return "blocked", "unknown", raw

                # 1) Catch-all probe using random non-existent address (cached per domain for 10 min)
                cached = _DOMAIN_PROBE_CACHE.get(domain)
                if cached and (now - cached[2]) < 600:
                    catch_all = cached[0]
                    raw["catch_all_cached"] = True
                else:
                    fake_code, _fake_msg = smtp.rcpt(fake_email)
                    raw["catch_all_probe_code"] = fake_code
                    if fake_code in (250, 251):
                        catch_all = "yes"
                    elif fake_code in (550, 551, 553, 554):
                        catch_all = "no"
                    else:
                        catch_all = "unknown"
                    _DOMAIN_PROBE_CACHE[domain] = (catch_all, "", now)

                # Reset before probing the target address (never send DATA!)
                try:
                    smtp.rset()
                    smtp.mail(settings.smtp_from_address)
                except Exception:
                    pass

                # 2) Target mailbox RCPT TO probe (no DATA sent)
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
            raw["note"] = "Outbound TCP port 25 blocked/unreachable on this host; individual mailbox acceptance cannot be verified directly."
            # Short-circuit port 25 probes for 10 minutes so lookups stay fast
            _PORT25_BLOCKED_UNTIL = time.time() + 600
            return "blocked", "unknown", raw
        except smtplib.SMTPException as exc:
            raw["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
            continue

    return "blocked", "unknown", raw


async def verify_email(email: str, classification: str = "discovered") -> VerificationResult:
    """Run Axiom's multi-stage honest verification pipeline (syntax, disposable, role, DNS/MX/SPF/DMARC, conservative SMTP & catch-all)."""
    addr = (email or "").strip().lower()
    syntax_ok = bool(SYNTAX_REGEX.match(addr)) and len(addr) <= 254 and ".." not in addr.split("@")[0]

    if not syntax_ok:
        return VerificationResult(
            syntax_ok=False,
            dns_ok=False,
            mx_ok=False,
            final_status="invalid",
            contact_confidence=0.0,
            raw_result={"reason": "invalid_syntax", "limitation": "Address failed RFC syntax validation."},
        )

    domain = addr.split("@", 1)[1]
    disposable = domain in DISPOSABLE_DOMAINS
    role_addr = is_role_address(addr)

    dns_ok, mx_ok, is_null_mx, mx_records, has_spf, has_dmarc, dns_note = await asyncio.to_thread(
        _resolve_dns_and_mx, domain
    )
    mail_provider = _detect_mail_provider(mx_records)

    smtp_status = "skipped"
    catch_all_status = "not_checked"
    smtp_raw: dict = {"enabled": settings.enable_smtp_probe}

    if settings.enable_smtp_probe and mx_ok and not disposable and not is_null_mx:
        if time.time() >= _PORT25_BLOCKED_UNTIL:
            await asyncio.sleep(max(0.2, min(settings.smtp_delay_seconds, 1.0)))
        smtp_status, catch_all_status, smtp_raw = await asyncio.to_thread(_smtp_rcpt_probe, addr, mx_records)

    # Determine honest final status & contact confidence (0..100)
    limitation = ""
    if is_null_mx:
        final_status = "invalid"
        base_conf = 0.0
        limitation = "Domain publishes an RFC 7505 Null MX record and does not accept email."
    elif disposable:
        final_status = "risky"
        base_conf = 18.0
        limitation = "Temporary / disposable email domain detected."
    elif not dns_ok:
        final_status = "invalid"
        base_conf = 5.0
        limitation = f"Domain failed DNS resolution ({dns_note or 'NXDOMAIN'})."
    elif not mx_ok:
        final_status = "risky"
        base_conf = 25.0
        limitation = "Domain resolves, but has no MX mail-routing records."
    elif smtp_status == "rejected":
        final_status = "invalid"
        base_conf = 8.0
        limitation = "Mail server explicitly rejected RCPT TO for this recipient."
    elif catch_all_status == "yes":
        final_status = "catch_all"
        base_conf = 54.0
        limitation = "Domain is catch-all (accepts arbitrary recipients); individual mailbox existence cannot be confirmed via SMTP."
    elif smtp_status == "accepted" and catch_all_status == "no":
        final_status = "valid_looking"
        base_conf = 94.0
        limitation = "SMTP accepted RCPT TO and rejected a random probe (no mail was sent)."
    elif smtp_status == "greylisted":
        final_status = "unknown"
        base_conf = 52.0
        limitation = "Mail server greylisted the probe; retry later."
    elif smtp_status == "blocked":
        final_status = "valid_looking"
        base_conf = 76.0 if classification == "discovered" else 50.0
        limitation = "MX valid, but outbound port 25 probe was blocked/refused; individual mailbox not directly confirmed."
    else:
        final_status = "valid_looking"
        base_conf = 78.0 if classification == "discovered" else 50.0
        limitation = "MX valid; SMTP probing disabled by config."

    # Slight trust boost when SPF + DMARC are both properly published
    if mx_ok and has_spf and has_dmarc and final_status == "valid_looking":
        base_conf = min(96.0, base_conf + 2.0)

    # Strict Axiom honesty rules:
    # 1) Inferred addresses are ALWAYS capped below discovered addresses unless non-catch-all SMTP accepted
    if classification == "inferred" and not (smtp_status == "accepted" and catch_all_status == "no"):
        base_conf = min(base_conf, 60.0)
    # 2) Generic role addresses are NEVER treated as high-quality decision-maker contacts
    if role_addr:
        base_conf = min(base_conf, 34.0)

    raw_result = {
        "dns_note": dns_note,
        "null_mx": is_null_mx,
        "mx_count": len(mx_records),
        "mail_provider": mail_provider,
        "has_spf": has_spf,
        "has_dmarc": has_dmarc,
        "disposable_list_version": "axiom-curated-2026-12 (105+ domains)",
        "smtp": smtp_raw,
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
        final_status=final_status,
        contact_confidence=round(min(100.0, max(0.0, base_conf)), 1),
        provider="axiom_verifier_v2",
        raw_result=raw_result,
    )
