"""Verify draft text is grounded in approved clause corpus."""

import re
from difflib import SequenceMatcher

from app.models.schemas import ClauseRecord


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().strip())


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.;])\s+", text)
    return [p.strip() for p in parts if len(p.strip()) > 40]


def verify_grounding(draft: str, source_clauses: list[ClauseRecord]) -> dict:
    """
    Ensure draft content derives from approved clauses.
    Flags sentences with low overlap to source corpus.
    """
    corpus = _normalize("\n".join(c.content for c in source_clauses))
    corpus_parts = [_normalize(c.content) for c in source_clauses]

    violations: list[str] = []
    draft_sents = _sentences(draft)

    for sent in draft_sents:
        norm = _normalize(sent)
        if norm in corpus:
            continue
        best = max(
            (SequenceMatcher(None, norm, part).ratio() for part in corpus_parts),
            default=0.0,
        )
        if best < 0.55:
            violations.append(sent[:120] + ("..." if len(sent) > 120 else ""))

    passed = len(violations) == 0
    return {
        "grounding_passed": passed,
        "ungrounded_segments": violations[:10],
        "grounding_score": 1.0 - (len(violations) / max(len(draft_sents), 1)),
    }
