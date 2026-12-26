"""Reply-time RAG: retrieve the persona's style examples and assemble the LLM prompt."""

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
from kifi_knwolegde_pipeline.inference.retrieval import retrieve_examples

__all__ = [
    "AssembledPrompt",
    "PersonaProfile",
    "PromptAssemblyError",
    "ReplyCheck",
    "Script",
    "StyleExample",
    "assemble_prompt",
    "check_against",
    "check_reply",
    "clean_reply",
    "detect_script",
    "extract_vocabulary",
    "find_msa_markers",
    "parse_script",
    "resolve_script",
    "retrieve_examples",
    "select_examples",
]
