import pytest

from ai import rag
from ai.service import contains_internal_prompt


def test_fragment_of_internal_instructions_is_recognized(monkeypatch):
    instructions = " ".join(f"placeholder{number}" for number in range(25))
    monkeypatch.setattr("ai.service.prompts.system_prompt_for", lambda _subject: instructions)
    assert contains_internal_prompt(instructions.upper())
    assert not contains_internal_prompt("Подробно объясни механизм фильтрации в почках.")


@pytest.mark.asyncio
async def test_corpus_scope_is_enforced_before_embedding(monkeypatch):
    monkeypatch.setattr(rag, "_index", [{"subject": "закрытый курс"}])

    async def no_external_call(_queries):
        pytest.fail("A corpus with no eligible entries needs no embedding")

    class Question:
        type = "theory"

        def question_text(self):
            return "Синтетический вопрос"

    monkeypatch.setattr(rag, "_embed_queries", no_external_call)
    matches, usage = await rag.search_for_task(Question(), allowed_subjects=frozenset({"открытый курс"}))
    assert matches == []
    assert usage == {"input_tokens": 0, "output_tokens": 0}
