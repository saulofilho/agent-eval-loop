"""Example support agent: 2 tools and a fake, deterministic "LLM".

Runs with no API key and no network. Use it to watch agent-eval-loop record:

    agent-eval-loop init
    python examples/support_agent.py
    agent-eval-loop traces ls
    agent-eval-loop traces show <id>

With a real LLM, replace fake_llm() with the SDK call: OpenAI calls are recorded
automatically, and so are Anthropic calls when opentelemetry-sdk is installed
(the Anthropic SDK emits its spans through OpenTelemetry).
"""

from __future__ import annotations

import sys
import zlib

import agent_eval_loop as loop

KB = {
    "password": "To change your password, go to Account → Security → Change password.",
    "invoice": "Copies of your invoices are under Billing → Invoices.",
    "delivery": "Deliveries take 3 to 7 business days after the payment is confirmed.",
}


@loop.tool()
def search_kb(query: str) -> list[dict]:
    """Searches knowledge base articles by keyword."""
    return [{"topic": k, "text": v} for k, v in KB.items() if k in query.lower()]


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
        if last["role"] == "user":
            reply = {"tool": "search_kb", "args": {"query": last["content"]}}
        elif last["role"] == "tool" and last["content"]:
            reply = {"text": last["content"][0]["text"]}
        else:
            reply = {"tool": "open_ticket",
                     "args": {"subject": messages[0]["content"], "email": messages[0]["email"]}}
        s.set_output(reply)
        words_in = sum(len(str(m.get("content", "")).split()) for m in messages)
        s.set_usage(tokens_in=words_in * 2, tokens_out=len(str(reply).split()) * 2)
        return reply


TOOLS = {"search_kb": search_kb, "open_ticket": open_ticket}


def answer(question: str, email: str) -> str:
    messages = [{"role": "user", "content": question, "email": email}]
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
