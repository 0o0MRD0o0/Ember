"""Ground-truth checks for destructive-action claims.

Small local models sometimes narrate an action ("The app has been uninstalled
successfully.") without ever calling a tool. Once a few of those lines sit in the chat
history the model imitates them as examples and keeps claiming work it never did.

This module detects past-tense success claims for uninstall/delete so that:

- ``sanitize_messages`` can drop unbacked claims from the conversation sent to the
  model (history entries with ``tools_ok`` containing a destructive tool are kept), and
- the chat engine can refuse to deliver a claim when no destructive tool actually
  succeeded in the current turn.
"""
from __future__ import annotations

import re

DESTRUCTIVE_TOOLS = frozenset({"uninstall_app", "delete_paths"})

# Sentences that are questions / conditionals / negations / necessities are not success claims.
_HYPOTHETICAL = re.compile(
    r"(?i)(?:\b(?:not|nothing|nobody|none|never|if|unless|whether|might|may|could|would|should|hopefully|"
    r"plan|plans|planning|try|tries|trying|attempt|attempting|before|until)\b|n't\b|"
    r"\b(?:has|have|had|needs?|needed)\s+to\b|\bto\s+be\s+(?:uninstalled|deleted|removed)\b)"
)

# Split sentence-like chunks. Colons kept inside so "Uninstalling HEX... The HEX..." splits.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")

_CLAIM_PATTERNS = [
    # ---- uninstall success
    re.compile(r"(?i)\bsuccessfully\s+uninstalled\b"),
    re.compile(r"(?i)\buninstalled\s+(?:successfully|completely|fully|cleanly)\b"),
    re.compile(
        r"(?i)\b(?:has|have|had|was|were|is|are|got)\s+(?:\w+\s+){0,3}?"
        r"(?:been\s+)?(?:\w+\s+){0,2}?uninstalled\b"
    ),
    re.compile(r"(?i)\buninstalled\s+(?:it|that|the\s+(?:app|application|program|software|package|tool))\b"),
    re.compile(r"(?i)\bi\s+(?:\w+\s+){0,2}?uninstalled\b"),
    re.compile(r"(?i)\buninstaller\s+(?:has\s+|had\s+)?(?:finished|completed|succeeded|ran)\b"),
    re.compile(r"(?i)\buninstall(?:ation)?\s+(?:is\s+|was\s+|has\s+been\s+)?(?:complete|completed|done|finished|successful|succeeded)\b"),
    # ---- delete / remove success
    re.compile(r"(?i)\bsuccessfully\s+(?:deleted|removed)\b"),
    re.compile(r"(?i)\b(?:permanently|fully|completely)\s+(?:deleted|removed)\b"),
    re.compile(
        r"(?i)\b(?:has|have|had|was|were|is|are|got)\s+(?:\w+\s+){0,3}?"
        r"(?:been\s+)?(?:\w+\s+){0,2}?(?:deleted|removed)\b"
    ),
    re.compile(r"(?i)\bi\s+(?:\w+\s+){0,2}?(?:deleted|removed)\b"),
    re.compile(r"(?i)\bdeleted\s+(?:it|that|the\s+(?:file|folder|app|application|program|directory))\b"),
    re.compile(r"(?i)\b(?:deleted|removed)\s+from\s+(?:your|the)\s+(?:pc|computer|system|machine)\b"),
    re.compile(
        r"(?i)\b(?:is|are|was|were)\s+no\s+longer\s+"
        r"(?:listed|installed|present|visible|on\s+(?:your|the)\s+(?:pc|computer|system))\b"
    ),
    re.compile(r"(?i)\b(?:folder|directory)\s+(?:has|had|was|is)\s+(?:\w+\s+){0,2}?(?:deleted|removed|gone)\b"),
    re.compile(r"(?i)\b(?:app|application|program|software)\s+(?:has\s+been|was|is)\s+(?:now\s+)?(?:gone|removed)\b"),
]


def claims_destructive_success(text: str) -> bool:
    """True when ``text`` asserts that an uninstall/delete already succeeded."""
    if not text:
        return False
    for piece in _SENTENCE_SPLIT.split(text):
        sentence = piece.strip()
        if not sentence:
            continue
        if _HYPOTHETICAL.search(sentence):
            continue
        for pat in _CLAIM_PATTERNS:
            if pat.search(sentence):
                return True
    return False


# A model saying it "can't open applications" while the tool layer is enabled is
# factually wrong (Qwen2.5-VL's stock template had no tool support, and once one
# such refusal lands in history the small model imitates it every turn). These
# phrases are stripped from history and trigger one reminder retry.
_CAPABILITY_REFUSAL = re.compile(
    r"(?i)(?:"
    r"\b(?:don'?t|do not|doesn'?t|cannot|can'?t|unable to|not able to)\s+"
    r"(?:have\s+(?:the\s+)?(?:ability|capability|permission)\s+to\s+|have\s+access\s+to\s+)?"
    r"(?:directly\s+)?"
    r"(?:open|launch|start|run|control|search|perform|execute|operate|access|assist\s+with\s+that)\b"
    r"[^.!?]{0,90}\b(?:applications?|apps?|programs?|desktop|browser|computer|pc|youtube|websites?|actions?)\b"
    r"|\b(?:don'?t|do not|cannot|can'?t)\s+have\s+(?:direct\s+)?access\s+to\s+(?:your|the|this)\s+"
    r"(?:desktop|pc|computer|machine|screen|system|files?)\b"
    r"|\b(?:i'?m|i am)\s+(?:just\s+)?a\s+[^.!?]{0,30}\bassistant\b[^.!?]{0,90}\b(?:can'?t|cannot|don'?t|do not|unable)\b"
    r")"
)


def claims_capability_refusal(text: str) -> bool:
    """True when a reply claims it cannot open apps / act on the PC."""
    return bool(text) and bool(_CAPABILITY_REFUSAL.search(text))


_MODEL_KEYS = ("role", "content", "images", "tool_calls", "tool_call_id", "name")


def sanitize_messages(messages: list[dict], tools_enabled: bool = False) -> list[dict]:
    """Strip unbacked destructive success claims (and, when tools are on, capability
    refusals) from history sent to the model.

    An assistant message is kept when it carries ``tools_ok`` naming a destructive
    tool (proof the action really ran). Everything else with a success claim is
    dropped so the model stops imitating its own old lies. Metadata keys are removed
    from the returned copies.
    """
    out: list[dict] = []
    for m in messages:
        role = m.get("role")
        content = str(m.get("content") or "")
        if role == "assistant":
            if claims_destructive_success(content):
                proof = {str(t) for t in (m.get("tools_ok") or [])}
                if not (proof & DESTRUCTIVE_TOOLS):
                    continue
            if (
                tools_enabled
                and not m.get("tool_calls")
                and claims_capability_refusal(content)
            ):
                continue
        item = {k: m[k] for k in _MODEL_KEYS if k in m}
        out.append(item)
    return out
