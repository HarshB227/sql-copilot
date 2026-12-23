"""LLM access behind one small interface so tests run offline."""
import re
import time
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMClient(Protocol):
    def complete_json(self, prompt: str, schema: type[T]) -> T: ...

    def complete_text(self, prompt: str) -> str: ...


class GeminiClient:
    def __init__(self, api_key: str, model: str, retries: int = 3):
        from google import genai  # imported lazily: tests never need the SDK configured

        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._retries = retries

    def _call(self, prompt: str, config: dict):
        last: Exception | None = None
        for attempt in range(self._retries):
            try:
                return self._client.models.generate_content(
                    model=self._model, contents=prompt, config=config
                )
            except Exception as exc:  # noqa: BLE001 - SDK raises several error types
                last = exc
                if attempt < self._retries - 1:  # no pointless sleep after the final failure
                    time.sleep(2**attempt)
        raise RuntimeError(f"Gemini call failed after {self._retries} attempts: {type(last).__name__}")

    def complete_json(self, prompt: str, schema: type[T]) -> T:
        response = self._call(
            prompt,
            {"response_mime_type": "application/json", "response_schema": schema, "temperature": 0},
        )
        return schema.model_validate_json(response.text)

    def complete_text(self, prompt: str) -> str:
        return (self._call(prompt, {"temperature": 0}).text or "").strip()


_TASK = re.compile(r"^TASK: (\w+)", re.MULTILINE)
_QUESTION = re.compile(r"^QUESTION: (.*)$", re.MULTILINE)


def _parse(prompt: str) -> tuple[str, str]:
    task = _TASK.search(prompt)
    question = _QUESTION.findall(prompt)
    return (task.group(1) if task else "", question[-1] if question else "")


class ScriptedLLM:
    """Test double: answers come from dictionaries keyed by question."""

    def __init__(self, intents=None, texts=None):
        self.intents = intents or {}
        self.texts = texts or {}
        self.calls: list[tuple[str, str, str]] = []

    def complete_json(self, prompt: str, schema: type[T]) -> T:
        task, question = _parse(prompt)
        self.calls.append(("json", task, question))
        if question not in self.intents:
            raise KeyError(f"no scripted intent for {question!r}")
        return self.intents[question]

    def complete_text(self, prompt: str) -> str:
        task, question = _parse(prompt)
        self.calls.append(("text", task, question))
        if (task, question) not in self.texts:
            raise KeyError(f"no scripted text for {(task, question)!r}")
        return self.texts[(task, question)]
