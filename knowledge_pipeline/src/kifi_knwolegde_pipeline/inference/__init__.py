"""Reply-time RAG: retrieve the persona's style examples and assemble the LLM prompt."""

from kifi_knwolegde_pipeline.inference.agent import AgentAnswer, PersonaAgent
from kifi_knwolegde_pipeline.inference.darija import (
    Script,
    detect_script,
    find_msa_markers,
)
from kifi_knwolegde_pipeline.inference.examples import (
    StyleExample,
    extract_vocabulary,
    select_examples,
)
from kifi_knwolegde_pipeline.inference.guard import (
    ReplyCheck,
    check_against,
    check_reply,
    clean_reply,
)
from kifi_knwolegde_pipeline.inference.persona import (
    PersonaProfile,
    parse_script,
    resolve_script,
)
from kifi_knwolegde_pipeline.inference.prompt import (
    AssembledPrompt,
    PromptAssemblyError,
    assemble_prompt,
)
from kifi_knwolegde_pipeline.inference.reply import (
    LLMResult,
    StructuredReply,
    compute_confidence,
    generate_reply,
    split_bubbles,
    to_stream_events,
)
from kifi_knwolegde_pipeline.inference.retrieval import retrieve_examples
from kifi_knwolegde_pipeline.inference.verification import (
    DEFAULT_PROBES,
    Probe,
    ProbeResult,
    VerificationReport,
    verify_agent,
)

__all__ = [
    "DEFAULT_PROBES",
    "AgentAnswer",
    "AssembledPrompt",
    "LLMResult",
    "PersonaAgent",
    "PersonaProfile",
    "Probe",
    "ProbeResult",
    "PromptAssemblyError",
    "ReplyCheck",
    "Script",
    "StructuredReply",
    "StyleExample",
    "VerificationReport",
    "assemble_prompt",
    "check_against",
    "check_reply",
    "clean_reply",
    "compute_confidence",
    "detect_script",
    "extract_vocabulary",
    "find_msa_markers",
    "generate_reply",
    "parse_script",
    "resolve_script",
    "retrieve_examples",
    "select_examples",
    "split_bubbles",
    "to_stream_events",
    "verify_agent",
]
