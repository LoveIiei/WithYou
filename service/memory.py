"""
Memory system — pgvector-based RAG for user fact storage and retrieval.
"""

import logging
import re

from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate

import config
from database import db
from llm import embed_documents, embed_query, fast_llm

logger = logging.getLogger(__name__)


class UserFact(BaseModel):
    has_fact: bool = Field(description="True only if the message states a permanent personal fact.")
    fact_text: str = Field(default="", description="The fact, phrased in third person about the user.")
    importance: int = Field(default=1, description="Rating 1-5.")


_EXTRACT_PROMPT = ChatPromptTemplate.from_messages([
    ("system", """Extract a PERMANENT personal fact about the user from their message, if there is one.
Focus ONLY on stable information like:
- Name, age, location, occupation
- Preferences (favorite color, food, hobbies)
- Family members, pets
- Important life details (birthday, allergies, etc.)

IGNORE temporary questions, commands, current activities/moods and small talk — set has_fact=false.

Rate importance 1-5:
- 5: Critical identity info (name, age, location, occupation)
- 4: Important personal details (family, preferences)
- 3: Useful context (hobbies, interests)
- 1-2: Trivial or temporary"""),
    ("user", "{input}"),
])
_extract_chain = _EXTRACT_PROMPT | fast_llm.with_structured_output(UserFact)

# Cheap pre-filter: only spend an LLM call when the message talks about the user.
_SELF_REFERENCE = re.compile(r"\b(i|i'm|im|i've|ive|my|me|mine|we|our)\b", re.IGNORECASE)
_MIN_WORDS = 4


def _worth_extracting(text: str) -> bool:
    return len(text.split()) >= _MIN_WORDS and bool(_SELF_REFERENCE.search(text))


async def retrieve_memories(user_id: str, query_text: str) -> list[str]:
    """Fetch the top-K most similar memories via cosine distance."""
    query_vector = await embed_query(query_text)
    async with db() as conn:
        rows = await conn.fetch(
            "SELECT memory_text FROM user_memories WHERE user_id = $1 "
            "ORDER BY embedding <=> $2 LIMIT $3",
            user_id, query_vector, config.MEMORY_TOP_K,
        )
    return [row["memory_text"] for row in rows]


async def store_memory(user_id: str, text: str) -> bool:
    """Embed and insert a fact unless a near-duplicate already exists. Returns True if stored."""
    [vector] = await embed_documents([text])
    async with db() as conn:
        nearest = await conn.fetchval(
            "SELECT embedding <=> $2 FROM user_memories WHERE user_id = $1 AND source = 'conversation' "
            "ORDER BY embedding <=> $2 LIMIT 1",
            user_id, vector,
        )
        if nearest is not None and nearest < config.MEMORY_DEDUP_DISTANCE:
            logger.debug(f"Skipping duplicate memory (distance {nearest:.3f})")
            return False
        await conn.execute(
            "INSERT INTO user_memories (user_id, memory_text, embedding, source) VALUES ($1, $2, $3, 'conversation')",
            user_id, text, vector,
        )
    return True


async def extract_and_save_memory_task(user_id: str, user_text: str) -> None:
    """Background task: extract a permanent fact from user text (importance >= 3)."""
    if not _worth_extracting(user_text):
        return
    try:
        result = await _extract_chain.ainvoke({"input": user_text})
        if result and result.has_fact and result.fact_text and result.importance >= 3:
            if await store_memory(user_id, result.fact_text):
                logger.info(f"Saved memory (importance {result.importance})")
    except Exception as e:
        logger.error(f"Memory extraction failed: {e}")
