"""agent-eval-loop: trace, score and improve LLM agents, locally.

    import agent_eval_loop as loop

    loop.init()                       # finds .agent-eval-loop/ from the current folder

    @loop.tool()
    def search(query: str) -> list[dict]: ...

    with loop.run("support", intent=question) as r:
        r.deliver(answer(question))
"""

from .tracing import Run, Span, enabled, init, run, shutdown, span, tool
from .version import __version__

__all__ = ["Run", "Span", "__version__", "enabled", "init", "run", "shutdown", "span", "tool"]
