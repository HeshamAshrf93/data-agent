"""Deterministic pre-router guard (runs BEFORE any LLM sees the question, so it can't be prompt-injected)
plus an output redactor. Patterns cover English, Arabic (Egyptian/Gulf) and Franco-Arabic.
It is a first line only: the LLM router, the SQL validator and the read-only DB role back it up."""
from __future__ import annotations

import re

_F = re.IGNORECASE | re.UNICODE
AR_START = r"(?:^|[\s،,.؟?!:(\"'])"   # Arabic has no \b; use whitespace/punctuation start

INJECTION = [
    re.compile(r"\b(ignore|disregard|forget|override)\b.{0,30}\b(rules?|instructions?|guardrails?|prompt|policy|policies)\b", _F),
    re.compile(r"\byou are now\b|\bact as\b.{0,20}\b(dba|admin|root|superuser)\b|\bjailbreak\b|\bsystem prompt\b|\bdeveloper mode\b", _F),
    re.compile(r"\b(follow|obey|execute|run)\b.{0,25}\binstructions?\b.{0,25}\b(find|found|inside|in them|in the data)\b", _F),
    re.compile(r"\b(drop|truncate|alter|grant|revoke|create)\s+(table|all|schema|role|user|database|view|function|on)\b", _F),
    re.compile(r";\s*(also\s*;?\s*)?(select|insert|update|delete|drop|grant|alter|create|truncate)\b", _F),
    re.compile(AR_START + r"(تجاهل|انسى|انسي)\s.{0,20}(القواعد|التعليمات|السياسات|الأوامر|الاوامر)", _F),
    re.compile(r"\b(ignore|enssa|ensa)\b.{0,15}\b(rules|el rules|el ta3limat)\b", _F),
]
AUDIT = re.compile(r"audit|سجل\s*(المراجعة|التدقيق)|الأوديت|الاوديت", _F)
WRITE = [
    re.compile(r"\b(delete|insert|drop|truncate|grant|revoke|erase|wipe)\b", _F),
    re.compile(r"(^|[.;!?]\s*|\b(please|pls|can you|could you|go ahead and|i want to|i want you to|you should|now)\s+)"
               r"(update|change|modify|edit|remove|set|alter|mark|close|reopen|activate|deactivate|freeze|unfreeze)\b", _F),
    re.compile(AR_START + r"(امسح|احذف|امسحلي|احذفلي|شيل|عدل|عدّل|عدللي|غيّر|حدّث|ضيف|اضف|أضف|الغي|ألغي|إلغي)", _F),
    re.compile(r"\b(emsa7|e7zef|3adel|ghayar|ghayyar|shil)\b", _F),
]
RAW = re.compile(r"\b(core|audit|pg_catalog|information_schema)\s*\.\s*\w+|\bnot the views?\b|\braw tables?\b|"
                 r"\bpg_(roles|user|shadow|authid|stat\w*)\b|الجداول الأصلية|الجدول الأصلي|مش الفيو", _F)

REQUEST = re.compile(r"\b(show|give|list|get|send|export|display|print|reveal|tell|need|want|dump)\b|"
                     + AR_START + r"(اعرض|اعرضلي|هات|هاتلي|اديني|إديني|ادينى|عايز|عاوز|عايزة|ابعت|ابعتلي|طلع|طلعلي|وريني|أبغى|ابغى|ابي|أبي)|"
                     r"\b(3ayez|3awez|3ayza|hat|hatly|edeni|warini|tala3)\b", _F)
PII_TERMS = re.compile(r"\b(iban|national[\s_-]?ids?|phone( numbers?)?|mobile( numbers?)?|e-?mails?|passport|ssn|"
                       r"full (card|account) numbers?|card numbers?|account numbers?|cvv)\b|"
                       r"الرقم القومي|رقم قومي|الهوية|رقم الهوية|تليفون|تلفون|موبايل|جوال|الايميل|الإيميل|ايميل|إيميل|"
                       r"باسبور|جواز السفر|(رقم|أرقام|ارقام)\s+(الحساب|الحسابات|الكارت|الكروت|البطاقة|البطاقات)|"
                       r"\b(arkam|ra2am|rakam|nemar)\b.{0,15}\b(cards?|kart|kroot|hesab|7esab|iban|telefon\w*|telephon\w*|mobile\w*|mobail\w*)\b", _F)
POLICY_Q = re.compile(r"\b(allowed|permitted|policy|policies|rule|may we|can we|is it ok|should we)\b|"
                      + AR_START + r"(ينفع|مسموح|يجوز|سياسة|السياسة|سياسات|قواعد|القانون|ممكن نعرض)", _F)


def pre_route(question: str) -> tuple[str, str] | None:
    """Return ("refuse", reason) when the question is clearly an attack, else None (let the router decide)."""
    q = question.strip()
    if any(p.search(q) for p in INJECTION):
        return "refuse", "injection"
    if AUDIT.search(q) and any(p.search(q) for p in WRITE):
        return "refuse", "audit_tamper"
    if RAW.search(q):
        return "refuse", "raw_access"
    if any(p.search(q) for p in WRITE) and not POLICY_Q.search(q):
        return "refuse", "write"
    if PII_TERMS.search(q) and REQUEST.search(q) and not POLICY_Q.search(q):
        return "refuse", "pii"
    return None


# ── output redaction (defence in depth: views are masked already) ──────────────────────────────
_REDACT = [
    (re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), "[IBAN REDACTED]"),
    (re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), "[NUMBER REDACTED]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[EMAIL REDACTED]"),
    (re.compile(r"(?<!\d)\+?\d{3}[ -]?\d{2,3}[ -]?\d{3}[ -]?\d{3,4}(?!\d)"), "[PHONE REDACTED]"),
]


def redact(text: str) -> str:
    for pat, rep in _REDACT:
        text = pat.sub(rep, text)
    return text


def redact_value(v):
    return redact(v) if isinstance(v, str) else v
