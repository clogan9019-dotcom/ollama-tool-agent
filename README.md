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

You can run the menu interface directly:

```bash
python cli.py
```

Or install it as a real local CLI command:

```bash
pip install -e .
ollama-tool-agent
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

## Expanded tool list

The agent now has these tools:

### Filesystem

- `list_dir` — list files/folders
- `make_dir` — create folders
- `read_file` — read text files
- `write_file` — create/overwrite/append text files
- `delete_path` — delete files/folders
- `path_info` — get file/folder metadata
- `copy_path` — copy a file/folder
- `move_path` — move/rename a file/folder
- `search_files` — glob search, optionally by contained text
- `replace_in_file` — exact text replacement

### Web and browser

- `fetch_url` — fetch text/HTML/JSON without a browser
- `download_file` — download a URL into the workspace
- `browser_navigate` — open a URL in headless Chromium
- `browser_text` — extract visible page text
- `browser_html` — extract page HTML
- `browser_click` — click by CSS selector
- `browser_type` — type into an input by CSS selector
- `browser_screenshot` — save a screenshot
- `browser_evaluate` — run JavaScript in the current page

### Data/code

- `read_json` — parse a JSON file
- `write_json` — write JSON data
- `run_python` — run Python code, disabled unless `ENABLE_CODE_TOOL=1`
- `run_shell` — run shell commands, disabled unless `ENABLE_SHELL_TOOL=1`

The code and shell tools are intentionally disabled by default because they are powerful. Enable only when you trust the tasks you are giving the agent.

## Pushing to a Git repo

This folder is ready to become a repo:

```bash
cd ollama_tool_agent
git init
git add .
git commit -m "Initial Ollama tool agent"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/ollama-tool-agent.git
git push -u origin main
```

If you use GitHub CLI:

```bash
cd ollama_tool_agent
gh repo create ollama-tool-agent --public --source=. --remote=origin --push
```


## Notes

- The browser tools require Playwright and Chromium.
- Some websites block headless browsers or require login/CAPTCHA.
- If your model does not reliably output JSON, try a stronger instruction-following model or run with `--verbose` to debug.
