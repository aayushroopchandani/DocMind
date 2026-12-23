from __future__ import annotations

from scripts.data_analysis_agent.analysis.models import (
    AMBIGUITY_PROMPT_VERSION,
    REQUIREMENTS_PROMPT_VERSION,
    TEXT_EVIDENCE_PROMPT_VERSION,
)
from scripts.data_analysis_agent.analysis.services.assessment.resolver import (
    ambiguity_model_name,
)
from scripts.data_analysis_agent.analysis.services.completion.extractor import (
    text_evidence_model_name,
)
from scripts.data_analysis_agent.analysis.services.requirements.extractor import (
    requirements_model_name,
)
from scripts.data_analysis_agent.retrieval.query_generation import (
    QUERY_GENERATION_PROMPT_VERSION,
    query_generation_model_name,
)


def phase7_model_versions() -> dict[str, str]:
    """Configured LLM identities that can participate in a Phase 1–7 run."""

    return {
        "query_generation": query_generation_model_name(),
        "requirements": requirements_model_name(),
        "ambiguity_resolution": ambiguity_model_name(),
        "text_evidence": text_evidence_model_name(),
    }


def phase7_prompt_versions() -> dict[str, str]:
    """Version every LLM prompt that can affect the prepared datasets."""

    return {
        "query_generation": QUERY_GENERATION_PROMPT_VERSION,
        "requirements": REQUIREMENTS_PROMPT_VERSION,
        "ambiguity_resolution": AMBIGUITY_PROMPT_VERSION,
        "text_evidence": TEXT_EVIDENCE_PROMPT_VERSION,
    }


__all__ = [
    "phase7_model_versions",
    "phase7_prompt_versions",
]
