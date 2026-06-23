# Ollama Tool Agent

This is a small Python project that connects to a local Ollama model and gives it tools for:

- Creating directories
- Listing directories
- Reading files
- Writing/appending files
- Deleting files/directories
- Opening pages in a headless Chromium browser
- Extracting page text
- Clicking elements
- Typing into fields
- Taking screenshots

All file operations are sandboxed to `ollama_tool_agent/workspace` by default.

## 1. Install

```bash
cd ollama_tool_agent
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
```

## 2. Start Ollama and pull a model

In another terminal:

```bash
ollama serve
ollama pull llama3.1
```

You can use a different model, for example `qwen2.5`, `mistral`, or another local Ollama model.


## Nice CLI menu

You can run the new menu interface with:

```bash
python cli.py
```

The menu includes:

- Chat with the agent
- Run a single task
- Browser task helper
- Workspace file manager
- Settings for model/host/max steps/verbosity
- Setup checker
- Help screen with examples

If `rich` is missing, install/update dependencies:

```bash
pip install -r requirements.txt
```

## 3. Run it

Interactive mode:

```bash
python agent.py --model llama3.1 --verbose
```

One-shot task:

```bash
python agent.py --model llama3.1 "Create a file called notes.txt with a short todo list, then read it back."
```

Browser example:

```bash
python agent.py --model llama3.1 --verbose "Open https://example.com in the headless browser and summarize the page text."
```

Screenshot example:

```bash
python agent.py --model llama3.1 --verbose "Open https://example.com and save a screenshot as example.png."
```

The screenshot will be saved under:

```text
ollama_tool_agent/workspace/example.png
```

## Changing the file workspace

Set `AGENT_WORKDIR` before running:

```bash
AGENT_WORKDIR=/path/to/my/sandbox python agent.py --model llama3.1
```

The code blocks path traversal, so the agent cannot use `../` or absolute paths to escape the sandbox.

## How it works

`agent.py` sends a system prompt to Ollama telling the model to respond with JSON actions. The model can either call a tool:

```json
{"type":"tool", "tool":"read_file", "args":{"path":"notes.txt"}}
```

or finish:

```json
{"type":"final", "answer":"Done."}
```

`tools.py` executes the requested tool, returns the observation to the model, and the loop continues until the model gives a final answer.

## Notes

- The browser tools require Playwright and Chromium.
- Some websites block headless browsers or require login/CAPTCHA.
- If your model does not reliably output JSON, try a stronger instruction-following model or run with `--verbose` to debug.
