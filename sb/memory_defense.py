"""Memory Defense: 45+ secret & PII detection patterns with redact or block policy.

Leaves `sb.redaction.redact_credentials` untouched for frozen equivalence contracts while
providing comprehensive defense-in-depth for agent retains, CLI scans, and API endpoints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final, Literal

from sb.redaction import CREDENTIAL_ASSIGNMENT

DefenseMode = Literal["redact", "block"]


@dataclass(frozen=True, slots=True)
class DefenseRule:
    name: str
    category: Literal["secret", "pii"]
    pattern: re.Pattern[str]
    validator: str | None = None  # optional extra validator: "luhn" | "kr_rrn"


@dataclass(frozen=True, slots=True)
class DefensePolicy:
    mode: DefenseMode = "redact"
    include_pii: bool = False
    allow_rules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DefenseFinding:
    rule: str
    category: Literal["secret", "pii"]
    start: int
    end: int
    preview: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "category": self.category,
            "start": self.start,
            "end": self.end,
            "preview": self.preview,
        }


@dataclass(frozen=True, slots=True)
class DefenseResult:
    mode: DefenseMode
    blocked: bool
    redacted_text: str
    findings: tuple[DefenseFinding, ...]
    counts_by_rule: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "blocked": self.blocked,
            "clean": len(self.findings) == 0,
            "findings_total": len(self.findings),
            "counts_by_rule": dict(self.counts_by_rule),
            "findings": [f.as_dict() for f in self.findings],
            "redacted_text": self.redacted_text,
        }


class MemoryDefenseBlockedError(ValueError):
    """Raised when `defend_text` blocks content containing secrets or PII."""

    def __init__(self, result: DefenseResult) -> None:
        self.result: DefenseResult = result
        rules = ", ".join(sorted(result.counts_by_rule))
        super().__init__(f"MEMORY_DEFENSE_BLOCKED: {rules}")


def _luhn_valid(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if not (13 <= len(digits) <= 19):
        return False
    total = 0
    parity = len(digits) % 2
    for idx, d in enumerate(digits):
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _kr_rrn_valid(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if len(digits) != 13:
        return False
    month = digits[2] * 10 + digits[3]
    day = digits[4] * 10 + digits[5]
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return False
    if digits[6] not in {1, 2, 3, 4, 5, 6, 7, 8}:
        return False
    weights = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
    check = (11 - (sum(d * w for d, w in zip(digits[:12], weights, strict=True)) % 11)) % 10
    return check == digits[12]


_SECRET_RULES: Final[tuple[DefenseRule, ...]] = (
    # Private keys & certificates
    DefenseRule(
        "pem_private_key",
        "secret",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            flags=re.DOTALL,
        ),
    ),
    DefenseRule(
        "pgp_private_key",
        "secret",
        re.compile(
            r"-----BEGIN PGP PRIVATE KEY BLOCK-----.*?-----END PGP PRIVATE KEY BLOCK-----",
            flags=re.DOTALL,
        ),
    ),
    # Cloud providers
    DefenseRule("aws_access_key", "secret", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|AIPA)[0-9A-Z]{16}\b")),
    DefenseRule(
        "aws_secret_key",
        "secret",
        re.compile(r"(?i)\baws_secret_access_key\s*[:=]\s*['\"]?[A-Za-z0-9/+=]{32,50}['\"]?"),
    ),
    DefenseRule("gcp_api_key", "secret", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    DefenseRule(
        "gcp_service_account",
        "secret",
        re.compile(r'"private_key_id"\s*:\s*"[0-9a-f]{32,64}"'),
    ),
    DefenseRule(
        "azure_storage_key",
        "secret",
        re.compile(r"(?i)AccountKey=[A-Za-z0-9+/]{40,}={0,2}"),
    ),
    DefenseRule(
        "cloudflare_api_token",
        "secret",
        re.compile(r"(?i)\bcloudflare[_-]?api[_-]?token\s*[:=]\s*['\"]?[A-Za-z0-9_-]{32,}['\"]?"),
    ),
    DefenseRule("digitalocean_token", "secret", re.compile(r"\bdop_v1_[0-9a-f]{64}\b")),
    DefenseRule("vercel_token", "secret", re.compile(r"(?i)\bvercel[_-]?token\s*[:=]\s*['\"]?[A-Za-z0-9_-]{20,}['\"]?")),
    DefenseRule("supabase_service_key", "secret", re.compile(r"\bsbp_[0-9a-f]{40}\b")),
    # AI / LLM providers
    DefenseRule("anthropic_api_key", "secret", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    DefenseRule("openai_project_key", "secret", re.compile(r"\bsk-proj-[A-Za-z0-9_-]{20,}\b")),
    DefenseRule("openai_api_key", "secret", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    DefenseRule("huggingface_token", "secret", re.compile(r"\bhf_[A-Za-z0-9]{24,}\b")),
    DefenseRule("groq_api_key", "secret", re.compile(r"\bgsk_[A-Za-z0-9]{24,}\b")),
    DefenseRule("xai_api_key", "secret", re.compile(r"\bxai-[A-Za-z0-9]{24,}\b")),
    DefenseRule("perplexity_api_key", "secret", re.compile(r"\bpplx-[A-Za-z0-9]{24,}\b")),
    DefenseRule("replicate_token", "secret", re.compile(r"\br8_[A-Za-z0-9]{24,}\b")),
    DefenseRule("hindsight_api_key", "secret", re.compile(r"\bhsk_[A-Za-z0-9_-]{20,}\b")),
    # Source control & package registries
    DefenseRule("github_pat_fine", "secret", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    DefenseRule("github_token", "secret", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    DefenseRule("gitlab_pat", "secret", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b")),
    DefenseRule("npm_token", "secret", re.compile(r"\bnpm_[A-Za-z0-9]{30,}\b")),
    DefenseRule("pypi_token", "secret", re.compile(r"\bpypi-[A-Za-z0-9_-]{40,}\b")),
    DefenseRule("docker_pat", "secret", re.compile(r"\bdckr_pat_[A-Za-z0-9_-]{20,}\b")),
    # Messaging & SaaS
    DefenseRule("slack_token", "secret", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")),
    DefenseRule(
        "slack_webhook",
        "secret",
        re.compile(r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+"),
    ),
    DefenseRule(
        "discord_webhook",
        "secret",
        re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]+"),
    ),
    DefenseRule(
        "telegram_bot_token",
        "secret",
        re.compile(r"\b\d{8,12}:AA[A-Za-z0-9_-]{30,40}\b"),
    ),
    DefenseRule("stripe_live_key", "secret", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    DefenseRule("stripe_webhook_secret", "secret", re.compile(r"\bwhsec_[0-9A-Za-z]{24,}\b")),
    DefenseRule("sendgrid_api_key", "secret", re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{20,}\b")),
    DefenseRule("twilio_api_key", "secret", re.compile(r"\bSK[0-9a-f]{32}\b")),
    DefenseRule("mailgun_api_key", "secret", re.compile(r"\bkey-[0-9a-f]{32}\b")),
    DefenseRule("linear_api_key", "secret", re.compile(r"\blin_api_[A-Za-z0-9]{30,}\b")),
    DefenseRule("notion_token", "secret", re.compile(r"\b(?:secret|ntn)_[A-Za-z0-9]{32,}\b")),
    DefenseRule("shopify_token", "secret", re.compile(r"\bshp(?:at|ca|pa|ss)_[0-9a-f]{32}\b")),
    DefenseRule(
        "sentry_dsn",
        "secret",
        re.compile(r"https://[0-9a-f]{32}@[a-z0-9.-]+\.ingest(?:\.[a-z0-9-]+)?\.sentry\.io/\d+"),
    ),
    DefenseRule("tailscale_auth_key", "secret", re.compile(r"\btskey-(?:auth|api)-[A-Za-z0-9_-]{16,}\b")),
    # Auth headers, JWT, DB connection strings, generic credential assignments
    DefenseRule(
        "jwt_token",
        "secret",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    DefenseRule(
        "bearer_token",
        "secret",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    ),
    DefenseRule(
        "basic_auth_header",
        "secret",
        re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/]{16,}={0,2}"),
    ),
    DefenseRule(
        "db_connection_uri",
        "secret",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^/\s:@]+:[^/\s@]{4,}@[^\s\"']+"
        ),
    ),
    DefenseRule(
        "credential_assignment",
        "secret",
        re.compile(
            CREDENTIAL_ASSIGNMENT.pattern +
            r"|\b(?:[A-Za-z0-9_.-]*(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|secret[_-]?key|auth[_-]?token|sb_web_token))\s*[:=]\s*['\"]?[^\s,;'\"]{8,}['\"]?"
        ),
    ),
)

_PII_RULES: Final[tuple[DefenseRule, ...]] = (
    DefenseRule(
        "kr_resident_registration",
        "pii",
        re.compile(r"\b\d{6}-[1-8]\d{6}\b"),
        validator="kr_rrn",
    ),
    DefenseRule(
        "credit_card",
        "pii",
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        validator="luhn",
    ),
    DefenseRule(
        "kr_mobile_phone",
        "pii",
        re.compile(r"\b01[016789]-\d{3,4}-\d{4}\b"),
    ),
    DefenseRule(
        "us_ssn",
        "pii",
        re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
    ),
    DefenseRule(
        "email_address",
        "pii",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,16}\b"),
    ),
)

ALL_DEFENSE_RULES: Final[tuple[DefenseRule, ...]] = _SECRET_RULES + _PII_RULES


def _passes_validator(rule: DefenseRule, value: str) -> bool:
    if rule.validator == "luhn":
        return _luhn_valid(value)
    if rule.validator == "kr_rrn":
        return _kr_rrn_valid(value)
    return True


def _safe_preview(value: str) -> str:
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-2:]} (len={len(value)})"


def scan_memory_defense(
    text: str,
    *,
    policy: DefensePolicy | None = None,
) -> DefenseResult:
    """Scan text against 45+ secret & optional PII rules and produce redacted text + findings."""
    eff = policy if policy is not None else DefensePolicy()
    rules = ALL_DEFENSE_RULES if eff.include_pii else _SECRET_RULES
    allowed = set(eff.allow_rules)

    raw_spans: list[tuple[int, int, DefenseRule, str]] = []
    for rule in rules:
        if rule.name in allowed:
            continue
        for m in rule.pattern.finditer(text):
            matched = m.group(0)
            if not _passes_validator(rule, matched):
                continue
            raw_spans.append((m.start(), m.end(), rule, matched))

    # Keep the earliest rule label while redacting the entire overlapping span.
    raw_spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    chosen: list[tuple[int, int, DefenseRule, str]] = []
    for start, end, rule, matched in raw_spans:
        if chosen and start < chosen[-1][1]:
            first, previous_end, previous_rule, previous_match = chosen[-1]
            chosen[-1] = (first, max(previous_end, end), previous_rule, previous_match)
        else:
            chosen.append((start, end, rule, matched))

    findings: list[DefenseFinding] = []
    counts: dict[str, int] = {}
    out_parts: list[str] = []
    pos = 0
    for start, end, rule, matched in chosen:
        out_parts.append(text[pos:start])
        out_parts.append(f"[REDACTED:{rule.name}]")
        pos = end
        findings.append(
            DefenseFinding(
                rule=rule.name,
                category=rule.category,
                start=start,
                end=end,
                preview=_safe_preview(matched),
            )
        )
        counts[rule.name] = counts.get(rule.name, 0) + 1
    out_parts.append(text[pos:])

    redacted_text = "".join(out_parts)
    blocked = eff.mode == "block" and len(findings) > 0
    return DefenseResult(
        mode=eff.mode,
        blocked=blocked,
        redacted_text=redacted_text,
        findings=tuple(findings),
        counts_by_rule=counts,
    )


def defend_text(text: str, *, policy: DefensePolicy | None = None) -> tuple[str, DefenseResult]:
    """Enforce Memory Defense policy: returns redacted text or raises MemoryDefenseBlockedError."""
    result = scan_memory_defense(text, policy=policy)
    if result.blocked:
        raise MemoryDefenseBlockedError(result)
    return result.redacted_text, result


def rule_catalog() -> dict[str, Any]:
    """Return metadata for all installed Memory Defense rules."""
    return {
        "total_rules": len(ALL_DEFENSE_RULES),
        "secret_rules": [r.name for r in _SECRET_RULES],
        "pii_rules": [r.name for r in _PII_RULES],
    }
