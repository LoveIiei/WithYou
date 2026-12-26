"""
Shared LLM / embedding clients. Create once, reuse everywhere.
"""

from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings

import config

# Conversational model (tools are bound in chat_handler)
chat_llm = ChatGoogleGenerativeAI(
    model=config.CHAT_MODEL,
    temperature=0.7,
    google_api_key=config.GOOGLE_API_KEY,
)

# Deterministic, cheap model for background work (fact extraction, summaries)
fast_llm = ChatGoogleGenerativeAI(
    model=config.FAST_MODEL,
    temperature=0,
    google_api_key=config.GOOGLE_API_KEY,
)

# Warmer cheap model for short generated messages (greetings)
creative_llm = ChatGoogleGenerativeAI(
    model=config.FAST_MODEL,
    temperature=0.6,
    google_api_key=config.GOOGLE_API_KEY,
)

_embeddings = GoogleGenerativeAIEmbeddings(
    model=config.EMBEDDING_MODEL,
    google_api_key=config.GOOGLE_API_KEY,
)


async def embed_query(text: str) -> list[float]:
    """Embed a search query (asymmetric retrieval: query side)."""
    return await _embeddings.aembed_query(
        text, task_type="RETRIEVAL_QUERY", output_dimensionality=config.EMBEDDING_DIM
    )


async def embed_documents(texts: list[str]) -> list[list[float]]:
    """Embed texts to be stored (asymmetric retrieval: document side)."""
    if not texts:
        return []
    return await _embeddings.aembed_documents(
        texts, task_type="RETRIEVAL_DOCUMENT", output_dimensionality=config.EMBEDDING_DIM
    )


def text_of(message) -> str:
    """Plain text of an LLM response (content may be a str or a list of content blocks)."""
    content = getattr(message, "content", message)
    if isinstance(content, list):
        return "\n".join(
            block if isinstance(block, str) else block.get("text", "")
            for block in content
            if isinstance(block, str) or block.get("type", "text") == "text"
        ).strip()
    if isinstance(content, dict):
        return str(content.get("text", "")).strip()
    return str(content).strip()
