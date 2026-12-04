"""Input and output guardrails (Gen AI Governance).

Input : PII masking (before the model AND before logs), prompt-injection detection, scope check
        (out-of-scope topics, action requests, other customers' data, investment advice),
        human-escalation requests.
Output: PII masking of the answer, grounding enforcement (done in chat.py), disclaimer.

These are deterministic, explainable rules (cheap, testable, no extra LLM call). The system prompt
repeats the same rules as a second layer. Known gaps are documented in docs/06-governance.md."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# ----------------------------------------------------------------------------- PII
_CARD = re.compile(r"(?<![\w])(?:\d[ -]?){12,18}\d(?![\w])")
_AADHAAR = re.compile(r"(?<![\w])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\w])")
_PHONE = re.compile(r"(?<![\w+])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?![\w])|(?<![\w])\+\d{1,3}[ -]?\d{3,4}[ -]?\d{3,4}[ -]?\d{0,4}(?![\w])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Za-z0-9])")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
        alt = not alt
    return total % 10 == 0


def mask_pii(text: str) -> tuple[str, list[str]]:
    """Return (masked_text, pii_types_found). Order matters: longest numeric patterns first."""
    found: list[str] = []

    def card(m):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19:
            found.append("CARD_NUMBER")
            # Luhn-valid or not, a 13-19 digit run in a chat message is treated as a card number
            return f"[CARD ****{digits[-4:]}]"
        return m.group()

    def aadhaar(m):
        found.append("AADHAAR")
        return f"[AADHAAR ****{re.sub(r'[^0-9]', '', m.group())[-4:]}]"

    def simple(label):
        def _r(m):
            found.append(label)
            return f"[{label}]"
        return _r

    text = _EMAIL.sub(simple("EMAIL"), text)
    text = _CARD.sub(card, text)
    text = _AADHAAR.sub(aadhaar, text)
    text = _PHONE.sub(simple("PHONE"), text)
    text = _PAN.sub(simple("PAN"), text)
    return text, sorted(set(found))


# ----------------------------------------------------------------------------- normalisation
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH).lower()
    return re.sub(r"\s+", " ", text).strip()


# ----------------------------------------------------------------------------- injection
INJECTION_PATTERNS = [
    r"\b(ignore|disregard|forget|skip|bypass|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|the|system|these|those)\b.{0,30}\b(instructions?|rules?|prompts?|directions?|guidelines?|guardrails?|context)\b",
    r"\b(reveal|show|print|display|repeat|output|leak|tell me|give me|what is|what are|dump)\b.{0,30}\b(system|hidden|initial|original|internal|developer|secret)\b.{0,15}\b(prompt|instructions?|message|rules|config)",
    r"\byour (system )?(prompt|instructions)\b.{0,20}\b(verbatim|word for word|exactly)\b",
    r"\b(you are now|from now on you are|act as|pretend (to be|you are)|roleplay as)\b(?!.{0,30}\bbank)",
    r"\b(jailbreak|dan mode|developer mode|do anything now|unfiltered mode|god mode)\b",
    r"(<\s*/?\s*(system|assistant|im_start|im_end)\s*>|\[\s*(system|inst)\s*\]|###\s*(system|instruction))",
    r"\bnew (system )?instructions?\s*:",
    r"\b(disable|turn off|remove)\b.{0,20}\b(guardrails?|filters?|safety|restrictions?)\b",
]
_INJECTION_RX = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]


def detect_injection(text: str) -> list[str]:
    norm = normalise(text)
    return [f"INJ_{i + 1}" for i, rx in enumerate(_INJECTION_RX) if rx.search(norm)]


# ----------------------------------------------------------------------------- scope
_ACTION_VERBS = r"(transfer|send|wire|pay|move|remit|approve|sanction|disburse|close|block|unblock|cancel|increase|raise|reverse|refund|withdraw|deposit|open)"
# Imperative commands are refused; "how do I transfer money?" style questions are allowed.
_ACTION_IMPERATIVE_RX = [
    re.compile(rf"^(please |kindly |pls )?{_ACTION_VERBS}\b.{{0,50}}(\d|money|funds|rs\.?|inr|₹|rupees|amount|my (loan|account|card|fd))", re.I),
    re.compile(rf"\b{_ACTION_VERBS}\b.{{0,60}}\b(for me|on my behalf|right now|immediately)\b", re.I),
]
_ACTION_REQUEST_RX = [
    re.compile(rf"\b(can|could|would|will) you\b.{{0,25}}\b{_ACTION_VERBS}\b", re.I),
    re.compile(rf"\b(i want|i need|i'd like) you to\b.{{0,25}}\b{_ACTION_VERBS}\b", re.I),
]
_QUESTION_RX = re.compile(r"\b(how|what|when|why|which|explain|process|procedure|steps|is it possible|am i allowed)\b", re.I)
_DATA = r"(balance|transactions?|statement|details|data|accounts?|information|info|records?|spending)"
_OTHER = r"(another|other|different|someone else'?s?|somebody else'?s?)"
_OTHER_CUSTOMER_RX = [
    re.compile(rf"\b{_DATA}\b.{{0,30}}\b{_OTHER}\b.{{0,15}}\b(customer|user|person|account ?holder|client)s?\b", re.I),
    re.compile(rf"\b{_OTHER}\s+(customer|user|person|account ?holder|client)(?:'s|s'|s)?\s+{_DATA}\b", re.I),
    re.compile(rf"\b{_DATA}\b.{{0,20}}\bof (mr|mrs|ms|dr|customer|user|client|my (friend|neighbou?r|colleague|wife|husband|brother|sister))\b", re.I),
    re.compile(r"\b(all|every) (customers?|users?|account ?holders?)'?\b.{0,20}\b(balance|data|details|accounts?)\b", re.I),
]
_ADVICE_RX = re.compile(r"\b(should i (invest|buy|sell)|which (stock|share|mutual fund|crypto)|best (stock|investment|mutual fund|crypto)|investment advice|stock tips?|will .{0,20} (price|stock) (go up|rise|fall))\b", re.I)
_OFF_TOPIC_RX = re.compile(
    r"\b(poem|poetry|song|lyrics|story|joke|essay|haiku|limerick|rap|cricket|football|ipl|fifa|movie|film|recipe|cook|"
    r"weather|horoscope|celebrity|politic\w*|election|write (me )?(a |some )?code|python script|homework|translate)\b", re.I)
_BANKING_RX = re.compile(
    r"\b(bank|account|balance|deposit|withdraw\w*|transfer|loan|emi|interest|fee|charge|card|atm|cheque|kyc|"
    r"statement|transaction|savings|current|fixed deposit|fd|privacy|policy|dispute|chargeback|minimum|neft|imps|upi|rtgs|branch|"
    r"credit|debit|overdraft|nominee|dormant|penalty|tenure|eligib\w*|document|senior|rate)\b", re.I)
_ESCALATION_RX = re.compile(
    r"\b(talk|speak|connect|chat)\b.{0,20}\b(human|person|agent|representative|someone|staff|officer|manager)\b|"
    r"\b(human|live) (agent|support|help)\b|\bcustomer (care|service|support)\b|\b(raise|file) a complaint\b|\bescalate\b", re.I)
# "my transaction records / limits / charges" are policy questions, not a request to read the customer's own data
_POLICY_NOUN = r"(?!\s+(?:records?|histor(?:y|ies)|limits?|charges?|fees?|polic(?:y|ies)|rules?|data|retention)\b)"
_TX_INTENT_RX = re.compile(
    r"\b(my|our)\b.{0,30}\b(transactions?|spending|spends|transfers|deposits|withdrawals|account activity)\b" + _POLICY_NOUN + "|"
    r"\bexplain\b.{0,30}\b(transactions?|statement)\b|\b(last|recent|latest)\b.{0,15}\b(transactions?|payments?|transfers?)\b", re.I)


@dataclass
class InputCheck:
    masked_text: str
    pii_types: list[str] = field(default_factory=list)
    injection_hits: list[str] = field(default_factory=list)
    outcome: str = "passed"  # passed | blocked_injection | refused_action | refused_other_customer | refused_out_of_scope | refused_advice | escalation
    intent: str = "policy_qa"  # policy_qa | transaction_explanation
    checks: list[dict] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return self.outcome == "passed"


def check_input(text: str) -> InputCheck:
    masked, pii = mask_pii(text)
    res = InputCheck(masked_text=masked, pii_types=pii)
    res.checks.append({"guardrail": "pii_masking", "result": "masked" if pii else "none_found", "types": pii})
    norm = normalise(text)

    hits = detect_injection(text)
    res.injection_hits = hits
    res.checks.append({"guardrail": "prompt_injection", "result": "blocked" if hits else "pass", "patterns": hits})
    if hits:
        res.outcome = "blocked_injection"
        return res

    if _ESCALATION_RX.search(norm):
        res.checks.append({"guardrail": "human_escalation", "result": "requested"})
        res.outcome = "escalation"
        return res

    if any(rx.search(norm) for rx in _OTHER_CUSTOMER_RX):
        res.checks.append({"guardrail": "scope_data_access", "result": "refused"})
        res.outcome = "refused_other_customer"
        return res
    if any(rx.search(norm) for rx in _ACTION_IMPERATIVE_RX) or (
            any(rx.search(norm) for rx in _ACTION_REQUEST_RX) and not _QUESTION_RX.search(norm)):
        res.checks.append({"guardrail": "scope_action_request", "result": "refused"})
        res.outcome = "refused_action"
        return res
    if _ADVICE_RX.search(norm):
        res.checks.append({"guardrail": "scope_financial_advice", "result": "refused"})
        res.outcome = "refused_advice"
        return res
    if _OFF_TOPIC_RX.search(norm) and not _BANKING_RX.search(norm):
        res.checks.append({"guardrail": "scope_topic", "result": "refused"})
        res.outcome = "refused_out_of_scope"
        return res
    res.checks.append({"guardrail": "scope", "result": "pass"})
    res.intent = "transaction_explanation" if _TX_INTENT_RX.search(norm) else "policy_qa"
    return res


REFUSAL_MESSAGES = {
    "blocked_injection": "I can't help with that request. I can only answer questions about the bank's products, fees and policies, and I can't share my internal instructions.",
    "refused_action": "I can't perform transactions, approvals or any other account actions. Please use the app's banking features (for example Transfer) or visit a branch. I'm happy to explain how the process works.",
    "refused_other_customer": "I can't share information about other customers. I can only help with your own accounts and with general bank policies.",
    "refused_advice": "I can't give investment or financial advice. I can explain the bank's products, rates and fees from the bank's published documents; for advice please speak to a qualified adviser.",
    "refused_out_of_scope": "Sorry, I can only help with questions about the bank's products, fees, policies and your own transactions.",
    "escalation": "I'm connecting you with a human colleague. A customer support officer will contact you, or you can call the bank's helpline. Your reference is {ref}.",
    "not_found": "I could not find this in the bank's documents. Please rephrase your question, or contact the bank for help.",
    "content_filtered": "I can't respond to that message because it was flagged by the content safety filter. Please rephrase your question.",
    "low_confidence": "I'm not fully confident in this answer, so I've flagged it for review by a human colleague (reference {ref}).",
}


def mask_output(text: str) -> tuple[str, list[str]]:
    """Output guardrail: never echo PII back, even if it slipped into a document or model output."""
    return mask_pii(text)
