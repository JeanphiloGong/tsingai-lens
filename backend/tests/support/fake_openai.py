from __future__ import annotations
from types import SimpleNamespace

class _FakeCompletions:
    def __init__(self, content):
        self._contents = [content] if isinstance(content, str) else list(content)
        self.calls = []
    def create(self, **kwargs):
        self.calls.append(kwargs)
        content = self._contents[min(len(self.calls)-1, len(self._contents)-1)]
        return SimpleNamespace(model="fake-model", usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120), choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))])
class _FakeOpenAIClient:
    def __init__(self, content, **_):
        self.chat = SimpleNamespace(completions=_FakeCompletions(content))
__all__ = ["_FakeOpenAIClient"]
