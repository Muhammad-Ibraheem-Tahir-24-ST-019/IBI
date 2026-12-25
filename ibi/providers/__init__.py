"""Chat/completion providers for IBI (Ollama and OpenAI-compatible endpoints)."""

from .base import ChatReply, Provider, ProviderError, ToolCall
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatibleProvider
from .registry import RECOMMENDED_MODELS, ProviderRegistry

__all__ = [
    "RECOMMENDED_MODELS",
    "ChatReply",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "Provider",
    "ProviderError",
    "ProviderRegistry",
    "ToolCall",
]
