#!/usr/bin/env python3
"""
A simple local Ollama-powered agent with file tools and a headless browser.

Start Ollama first, for example:
    ollama serve
    ollama pull llama3.1

Install dependencies:
    pip install -r requirements.txt
    python -m playwright install chromium

Run:
    python agent.py --model llama3.1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, Dict, List, Optional

import requests

from tools import call_tool, tool_specs_json, WORKDIR, BROWSER


SYSTEM_PROMPT = f"""You are a local tool-using assistant powered by Ollama.

You can use tools to inspect and modify files in a sandbox and operate a headless browser.
The file sandbox root is: {WORKDIR}

Available tools:
{tool_specs_json()}

You must answer in exactly one of these JSON formats and with no extra text:

1) To use a tool:
{{"type":"tool", "tool":"tool_name", "args":{{...}}}}

2) To answer the user when finished:
{{"type":"final", "answer":"your answer"}}

Rules:
- Use tools when they are needed to complete the user request.
- Keep file paths relative to the sandbox root.
- Never attempt to escape the sandbox with ../ or absolute paths.
- If browser interaction fails, explain the issue and suggest next steps.
- Do not invent tool results. Use the actual tool observation.
"""


def _messages_to_prompt(messages: List[Dict[str, str]]) -> str:
    """Fallback prompt format for older Ollama versions that do not have /api/chat."""
    parts = []
    for msg in messages:
        role = msg.get("role", "user").upper()
        parts.append(f"{role}:\n{msg.get('content', '')}")
    parts.append("ASSISTANT:\n")
    return "\n\n".join(parts)


def ollama_chat(host: str, model: str, messages: List[Dict[str, str]], temperature: float = 0.2) -> str:
    """Call Ollama. Prefer /api/chat, but fall back to /api/generate for older Ollama builds."""
    base = host.rstrip("/")
    chat_payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }

    chat_resp = requests.post(base + "/api/chat", json=chat_payload, timeout=180)
    if chat_resp.status_code != 404:
        chat_resp.raise_for_status()
        data = chat_resp.json()
        return data["message"]["content"]

    # Older Ollama versions may only support /api/generate.
    generate_payload = {
        "model": model,
        "prompt": _messages_to_prompt(messages),
        "stream": False,
        "options": {"temperature": temperature},
    }
    gen_resp = requests.post(base + "/api/generate", json=generate_payload, timeout=180)
    if gen_resp.status_code == 404:
        detail = gen_resp.text.strip() or chat_resp.text.strip()
        raise RuntimeError(
            "Ollama returned 404. This usually means either the model is not pulled "
            f"or your Ollama version/host is wrong. Model={model!r}, host={base!r}. "
            f"Run `ollama list` and `ollama pull {model}`. Details: {detail[:500]}"
        )
    gen_resp.raise_for_status()
    data = gen_resp.json()
    return data.get("response", "")


def extract_json(text: str) -> Dict[str, Any]:
    """Parse JSON even if the model wraps it in code fences or surrounding prose."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def run_agent(prompt: str, model: str, host: str, max_steps: int, temperature: float, verbose: bool) -> str:
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    for step in range(1, max_steps + 1):
        raw = ollama_chat(host, model, messages, temperature=temperature)
        if verbose:
            print(f"\n[model step {step}] {raw}", file=sys.stderr)

        try:
            action = extract_json(raw)
        except Exception as e:
            # Give the model one chance to repair its output.
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content": f"Your last response was not valid JSON ({e}). Return only valid JSON using the required schema."})
            continue

        if action.get("type") == "final":
            return str(action.get("answer", ""))

        if action.get("type") == "tool":
            tool_name = action.get("tool")
            args = action.get("args") or {}
            if verbose:
                print(f"[tool] {tool_name}({json.dumps(args, ensure_ascii=False)})", file=sys.stderr)
            result = call_tool(tool_name, args)
            if verbose:
                print(f"[observation] {json.dumps(result, ensure_ascii=False)[:3000]}", file=sys.stderr)
            messages.append({"role": "assistant", "content": json.dumps(action, ensure_ascii=False)})
            messages.append({"role": "user", "content": "Tool observation: " + json.dumps(result, ensure_ascii=False)})
            continue

        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": "Invalid action type. Use type 'tool' or 'final'."})

    return f"Stopped after {max_steps} steps without a final answer. Try increasing --max-steps."


def main() -> int:
    parser = argparse.ArgumentParser(description="Ollama local tool agent with file and browser tools")
    parser.add_argument("prompt", nargs="*", help="Task for the agent. If omitted, starts interactive mode.")
    parser.add_argument("--model", default="llama3.1", help="Ollama model name, e.g. llama3.1, qwen2.5, mistral")
    parser.add_argument("--host", default="http://localhost:11434", help="Ollama host URL")
    parser.add_argument("--max-steps", type=int, default=12, help="Maximum model/tool loop steps")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--verbose", "-v", action="store_true", help="Show model/tool loop details")
    args = parser.parse_args()

    try:
        if args.prompt:
            prompt = " ".join(args.prompt)
            print(run_agent(prompt, args.model, args.host, args.max_steps, args.temperature, args.verbose))
        else:
            print("Ollama Tool Agent. Type 'exit' to quit.")
            print(f"Workspace: {WORKDIR}")
            while True:
                try:
                    prompt = input("\nYou> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if prompt.lower() in {"exit", "quit"}:
                    break
                if not prompt:
                    continue
                print("\nAgent>", run_agent(prompt, args.model, args.host, args.max_steps, args.temperature, args.verbose))
    finally:
        BROWSER.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
