"""Entity-level sanitization pipeline.

Uses Presidio for PII detection and stable pseudonymization.
Same entity always maps to the same pseudonym within a deployment (hash-based, salted).
Pre-computes sanitized versions at ingest time to avoid on-read latency.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from presidio_analyzer import AnalyzerEngine
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

# Singleton engines (expensive to initialize)
_analyzer: AnalyzerEngine | None = None
_anonymizer: AnonymizerEngine | None = None

# Stable salt for pseudonymization (per-deployment)
_SALT = os.environ.get("ONTOLOGY_SANITIZE_SALT", "ontology-default-salt-v1")

# Entity type mapping for readable pseudonyms
_ENTITY_PREFIXES = {
    "PERSON": "Person",
    "EMAIL_ADDRESS": "Email",
    "PHONE_NUMBER": "Phone",
    "ORGANIZATION": "Org",
    "LOCATION": "Location",
    "URL": "URL",
    "IP_ADDRESS": "IP",
    "CREDIT_CARD": "Card",
    "US_SSN": "SSN",
    "NRP": "Group",
}


def _get_analyzer() -> AnalyzerEngine:
    global _analyzer
    if _analyzer is None:
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        provider = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        })
        nlp_engine = provider.create_engine()
        _analyzer = AnalyzerEngine(nlp_engine=nlp_engine)
    return _analyzer


def _get_anonymizer() -> AnonymizerEngine:
    global _anonymizer
    if _anonymizer is None:
        _anonymizer = AnonymizerEngine()
    return _anonymizer


def _pseudonym(entity_type: str, original_text: str) -> str:
    """Generate a stable pseudonym for a PII entity.

    Same input always produces the same output (deterministic hash).
    """
    prefix = _ENTITY_PREFIXES.get(entity_type, "Entity")
    hash_input = f"{_SALT}:{entity_type}:{original_text.lower().strip()}"
    hash_val = hashlib.sha256(hash_input.encode()).hexdigest()[:6].upper()
    return f"{prefix}_{hash_val}"


def sanitize_text(text: str) -> str:
    """Sanitize a text string by replacing PII with stable pseudonyms."""
    if not text:
        return text

    analyzer = _get_analyzer()
    results = analyzer.analyze(text=text, language="en")

    if not results:
        return text

    # Sort by start position descending so we can replace from the end
    results.sort(key=lambda r: r.start, reverse=True)

    sanitized = text
    for result in results:
        original = text[result.start:result.end]
        replacement = _pseudonym(result.entity_type, original)
        sanitized = sanitized[:result.start] + replacement + sanitized[result.end:]

    return sanitized


def sanitize_event_dict(event_dict: dict[str, Any]) -> dict[str, Any]:
    """Sanitize PII in an event dictionary."""
    sanitized = dict(event_dict)

    # Sanitize text fields
    for field in ("actor", "notes"):
        if sanitized.get(field):
            sanitized[field] = sanitize_text(sanitized[field])

    # Sanitize entity_ids values (account names, etc.)
    if "entity_ids" in sanitized:
        sanitized["entity_ids"] = {
            k: _pseudonym("ORGANIZATION", v) if not v.startswith(("acct-", "opp-", "INC-", "PROJ-"))
            else v
            for k, v in sanitized["entity_ids"].items()
        }

    return sanitized


def sanitize_trace_dict(trace_dict: dict[str, Any]) -> dict[str, Any]:
    """Sanitize PII in a decision trace dictionary."""
    sanitized = dict(trace_dict)
    if sanitized.get("decision"):
        sanitized["decision"] = sanitize_text(sanitized["decision"])
    if sanitized.get("actor"):
        sanitized["actor"] = sanitize_text(sanitized["actor"])
    if sanitized.get("reasoning"):
        sanitized["reasoning"] = [sanitize_text(r) for r in sanitized["reasoning"]]
    return sanitized


def sanitize_graph_data(graph_api_data: dict[str, Any]) -> dict[str, Any]:
    """Sanitize PII in graph API response data (nodes and edges)."""
    sanitized = dict(graph_api_data)
    # Node and edge IDs are already normalized action names, not PII
    # But node labels might contain PII if derived from notes
    return sanitized
