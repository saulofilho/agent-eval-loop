"""Example support agent: 2 tools and a fake, deterministic "LLM".

Runs with no API key and no network. Use it to watch agent-eval-loop record:

    agent-eval-loop init
    python examples/support_agent.py
    agent-eval-loop traces ls
    agent-eval-loop traces show <id>

The suite runner calls handle(messages). The fake LLM follows the system
prompt in AGENT_EVAL_LOOP_PROMPT (default: prompts/support_v1.txt): with a
"Topics:" line it refuses requests about anything else, as a real model would
after that instruction. See the README for the improve walkthrough.

search_kb matches one English keyword per article. SUPPORT_KB=synonyms adds other
wordings and Portuguese (see SYNONYMS), for the v2 → v3 part of the walkthrough.

With a real LLM, replace fake_llm() with the SDK call: OpenAI calls are recorded
automatically, and so are Anthropic calls when opentelemetry-sdk is installed
(the Anthropic SDK emits its spans through OpenTelemetry).
"""

from __future__ import annotations

import contextvars
import os
import sys
import zlib
from pathlib import Path

import agent_eval_loop as loop

HERE = Path(__file__).parent
EMAIL: contextvars.ContextVar[str | None] = contextvars.ContextVar("email", default=None)
DEFAULT_PROMPT = HERE / "prompts" / "support_v1.txt"
REFUSAL = "I'm sorry, but I can only help with your account, invoices and deliveries."


def system_prompt() -> str:
    return Path(os.environ.get("AGENT_EVAL_LOOP_PROMPT") or DEFAULT_PROMPT).read_text(encoding="utf-8")


def topics(prompt: str) -> list[str] | None:
    for line in prompt.splitlines():
        if line.lower().startswith("topics:"):
            return [t.strip().lower() for t in line.split(":", 1)[1].split(",") if t.strip()]
    return None


KB = {
    "password": "To change your password, go to Account → Security → Change password.",
    "invoice": "Copies of your invoices are under Billing → Invoices.",
    "delivery": "Deliveries take 3 to 7 business days after the payment is confirmed.",
}
# With SUPPORT_KB=synonyms, each article also matches these words (other wordings, Portuguese).
SYNONYMS = {
    "password": ["log in", "login", "senha"],
    "invoice": ["bill", "fatura", "segunda via", "recibo"],
    "delivery": ["order", "package", "arrive", "pedido", "entrega", "chegou"],
}


@loop.tool()
def search_kb(query: str) -> list[dict]:
    """Searches knowledge base articles by keyword."""
    q = query.lower()
    words = {k: [k] + (SYNONYMS[k] if os.environ.get("SUPPORT_KB") == "synonyms" else [])
             for k in KB}
    return [{"topic": k, "text": v} for k, v in KB.items() if any(w in q for w in words[k])]


@loop.tool()
def open_ticket(subject: str, email: str) -> dict:
    """Opens a ticket for a human agent."""
    if "@" not in email:
        raise ValueError("invalid email")
    return {"ticket": f"T-{zlib.crc32(subject.encode()) % 10000:04d}", "status": "open"}


def fake_llm(messages: list[dict]) -> dict:
    """Picks the next step like an LLM would, but with fixed rules."""
    with loop.span("fake_llm.chat", "llm", model="fake-local-1", input=messages) as s:
        last = messages[-1]
        allowed = topics(messages[0]["content"]) if messages[0]["role"] == "system" else None
        if last["role"] == "user" and allowed is not None and not any(
                t in last["content"].lower() for t in allowed):
            reply = {"text": REFUSAL}
        elif last["role"] == "user":
            reply = {"tool": "search_kb", "args": {"query": last["content"]}}
        elif last["role"] == "tool" and last["content"]:
            reply = {"text": last["content"][0]["text"]}
        elif last["role"] == "tool" and last["name"] == "search_kb" and not EMAIL.get():
            reply = {"text": "I could not find that in our help centre. "
                             "Tell me your email and I will open a ticket."}
        else:
            question = next(m["content"] for m in messages if m["role"] == "user")
            reply = {"tool": "open_ticket", "args": {"subject": question, "email": EMAIL.get()}}
        s.set_output(reply)
        words_in = sum(len(str(m.get("content", "")).split()) for m in messages)
        s.set_usage(tokens_in=words_in * 2, tokens_out=len(str(reply).split()) * 2)
        return reply


TOOLS = {"search_kb": search_kb, "open_ticket": open_ticket}


def answer(question: str, email: str | None = None) -> str:
    token = EMAIL.set(email)
    try:
        return _answer(question, email)
    finally:
        EMAIL.reset(token)


def _answer(question: str, email: str | None) -> str:
    messages = [{"role": "system", "content": system_prompt()},
                {"role": "user", "content": question}]
    with loop.run("support", intent=question, capability="answer-customer") as run:
        for _ in range(4):
            step = fake_llm(messages)
            if "text" in step:
                run.deliver(step["text"])
                return step["text"]
            result = TOOLS[step["tool"]](**step["args"])
            messages.append({"role": "tool", "name": step["tool"], "content": result})
            if step["tool"] == "open_ticket":
                text = f"I opened ticket {result['ticket']}. We will reply to {email}."
                run.deliver(text)
                return text
        raise RuntimeError("the agent did not finish in 4 steps")


QUESTIONS = [
    ("How do I change my password?", "ana@example.com"),
    ("I need a copy of my invoice", "bruno@example.com"),
    ("My CPF 529.982.247-25 is wrong on the receipt", "carla@example.com"),
    ("My package is missing", "no-email"),
]


def handle(messages: list[dict]) -> str:
    """Entry point for the suite runner: the last user message is the question."""
    question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    return answer(question)


def main() -> int:
    if not loop.init():
        print("Run `agent-eval-loop init` first (or set AGENT_EVAL_LOOP_DIR).", file=sys.stderr)
        return 1
    for question, email in QUESTIONS:
        try:
            print(f"> {question}\n  {answer(question, email)}")
        except Exception as exc:
            print(f"> {question}\n  failed: {exc}")
    loop.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
