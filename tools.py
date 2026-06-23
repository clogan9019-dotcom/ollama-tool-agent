"""
Tool implementations for the Ollama tool agent.

All file operations are sandboxed to AGENT_WORKDIR, defaulting to ./workspace
next to this file. Browser tools require Playwright and browser binaries:
    pip install -r requirements.txt
    python -m playwright install chromium
"""
from __future__ import annotations

import os
import json
import shutil
import fnmatch
import subprocess
import tempfile
import time
import sys
from pathlib import Path
from typing import Any, Dict, Optional, List

import requests


BASE_DIR = Path(__file__).resolve().parent
WORKDIR = Path(os.environ.get("AGENT_WORKDIR", BASE_DIR / "workspace")).resolve()
WORKDIR.mkdir(parents=True, exist_ok=True)


def _safe_path(path: str) -> Path:
    """Resolve a path and ensure it stays inside WORKDIR."""
    if not path:
        raise ValueError("path is required")
    p = (WORKDIR / path).resolve()
    if not str(p).startswith(str(WORKDIR)):
        raise PermissionError("Path escapes AGENT_WORKDIR sandbox")
    return p


def tool_list_dir(path: str = ".") -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if not p.is_dir():
        return {"ok": False, "error": f"Not a directory: {path}"}
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        entries.append({
            "name": child.name,
            "type": "dir" if child.is_dir() else "file",
            "size": child.stat().st_size if child.is_file() else None,
        })
    return {"ok": True, "workdir": str(WORKDIR), "path": path, "entries": entries}


def tool_make_dir(path: str) -> Dict[str, Any]:
    p = _safe_path(path)
    p.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": str(p.relative_to(WORKDIR))}


def tool_read_file(path: str, max_chars: int = 20000) -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if not p.is_file():
        return {"ok": False, "error": f"Not a file: {path}"}
    text = p.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    return {
        "ok": True,
        "path": str(p.relative_to(WORKDIR)),
        "content": text[:max_chars],
        "truncated": truncated,
        "chars": len(text),
    }


def tool_write_file(path: str, content: str, append: bool = False) -> Dict[str, Any]:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with p.open(mode, encoding="utf-8") as f:
        f.write(content)
    return {"ok": True, "path": str(p.relative_to(WORKDIR)), "bytes": p.stat().st_size, "append": append}


def tool_delete_path(path: str) -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return {"ok": True, "deleted": path}


def tool_path_info(path: str = ".") -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    st = p.stat()
    return {
        "ok": True,
        "path": str(p.relative_to(WORKDIR)),
        "type": "dir" if p.is_dir() else "file",
        "size": st.st_size,
        "modified_epoch": st.st_mtime,
        "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
    }


def tool_copy_path(src: str, dst: str, overwrite: bool = False) -> Dict[str, Any]:
    source = _safe_path(src)
    dest = _safe_path(dst)
    if not source.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    if dest.exists() and not overwrite:
        return {"ok": False, "error": f"Destination exists: {dst}. Set overwrite=true."}
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(source, dest)
    else:
        shutil.copy2(source, dest)
    return {"ok": True, "src": src, "dst": dst}


def tool_move_path(src: str, dst: str, overwrite: bool = False) -> Dict[str, Any]:
    source = _safe_path(src)
    dest = _safe_path(dst)
    if not source.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    if dest.exists():
        if not overwrite:
            return {"ok": False, "error": f"Destination exists: {dst}. Set overwrite=true."}
        if dest.is_dir():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(dest))
    return {"ok": True, "src": src, "dst": dst}


def tool_search_files(pattern: str = "*", path: str = ".", contains: Optional[str] = None, max_results: int = 100) -> Dict[str, Any]:
    root = _safe_path(path)
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Directory not found: {path}"}
    results: List[Dict[str, Any]] = []
    for item in root.rglob("*"):
        rel = str(item.relative_to(WORKDIR))
        if not fnmatch.fnmatch(item.name, pattern) and not fnmatch.fnmatch(rel, pattern):
            continue
        if contains is not None and item.is_file():
            try:
                text = item.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if contains not in text:
                continue
        elif contains is not None:
            continue
        results.append({"path": rel, "type": "dir" if item.is_dir() else "file", "size": item.stat().st_size if item.is_file() else None})
        if len(results) >= max_results:
            break
    return {"ok": True, "results": results, "truncated": len(results) >= max_results}


def tool_replace_in_file(path: str, old: str, new: str, count: int = -1) -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    text = p.read_text(encoding="utf-8", errors="replace")
    occurrences = text.count(old)
    if occurrences == 0:
        return {"ok": False, "error": "Text to replace was not found"}
    updated = text.replace(old, new, count if count and count > 0 else occurrences)
    p.write_text(updated, encoding="utf-8")
    return {"ok": True, "path": path, "replacements": min(occurrences, count) if count and count > 0 else occurrences}


def tool_fetch_url(url: str, max_chars: int = 20000) -> Dict[str, Any]:
    r = requests.get(url, timeout=30, headers={"User-Agent": "OllamaToolAgent/1.0"})
    content_type = r.headers.get("content-type", "")
    text = r.text if "text" in content_type or "json" in content_type or "html" in content_type else ""
    return {
        "ok": True,
        "url": r.url,
        "status": r.status_code,
        "content_type": content_type,
        "text": text[:max_chars],
        "truncated": len(text) > max_chars,
    }


def tool_download_file(url: str, path: str, overwrite: bool = False) -> Dict[str, Any]:
    p = _safe_path(path)
    if p.exists() and not overwrite:
        return {"ok": False, "error": f"Destination exists: {path}. Set overwrite=true."}
    p.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, timeout=60, stream=True, headers={"User-Agent": "OllamaToolAgent/1.0"}) as r:
        r.raise_for_status()
        with p.open("wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
    return {"ok": True, "url": url, "path": str(p.relative_to(WORKDIR)), "bytes": p.stat().st_size}


def tool_read_json(path: str) -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    return {"ok": True, "path": path, "data": json.loads(p.read_text(encoding="utf-8"))}


def tool_write_json(path: str, data: Any, indent: int = 2) -> Dict[str, Any]:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ok": True, "path": str(p.relative_to(WORKDIR)), "bytes": p.stat().st_size}


def tool_run_python(code: str, timeout: int = 10) -> Dict[str, Any]:
    if os.environ.get("ENABLE_CODE_TOOL", "").lower() not in {"1", "true", "yes"}:
        return {"ok": False, "error": "Python execution tool is disabled. Set ENABLE_CODE_TOOL=1 to enable it."}
    with tempfile.NamedTemporaryFile("w", suffix=".py", dir=WORKDIR, delete=False, encoding="utf-8") as f:
        f.write(code)
        temp_path = Path(f.name)
    try:
        proc = subprocess.run(
            [sys.executable if 'sys' in globals() else 'python', str(temp_path)],
            cwd=WORKDIR,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        return {"ok": proc.returncode == 0, "returncode": proc.returncode, "stdout": proc.stdout[-20000:], "stderr": proc.stderr[-20000:]}
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error": f"Timed out after {timeout}s", "stdout": (e.stdout or "")[-20000:], "stderr": (e.stderr or "")[-20000:]}
    finally:
        try:
            temp_path.unlink()
        except Exception:
            pass


def tool_run_shell(command: str, timeout: int = 20) -> Dict[str, Any]:
    if os.environ.get("ENABLE_SHELL_TOOL", "").lower() not in {"1", "true", "yes"}:
        return {"ok": False, "error": "Shell tool is disabled. Set ENABLE_SHELL_TOOL=1 to enable it. Warning: shell commands are powerful."}
    try:
        proc = subprocess.run(command, cwd=WORKDIR, shell=True, text=True, capture_output=True, timeout=timeout)
        return {"ok": proc.returncode == 0, "returncode": proc.returncode, "stdout": proc.stdout[-20000:], "stderr": proc.stderr[-20000:]}
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error": f"Timed out after {timeout}s", "stdout": (e.stdout or "")[-20000:], "stderr": (e.stderr or "")[-20000:]}


class BrowserSession:
    def __init__(self) -> None:
        self._pw = None
        self._browser = None
        self._page = None

    def _ensure(self):
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            raise RuntimeError(
                "Playwright is not installed. Run: pip install -r requirements.txt && python -m playwright install chromium"
            ) from e
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._page = self._browser.new_page(viewport={"width": 1280, "height": 900})
        return self._page

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
        self._browser = self._page = self._pw = None

    def navigate(self, url: str, wait_until: str = "domcontentloaded") -> Dict[str, Any]:
        page = self._ensure()
        response = page.goto(url, wait_until=wait_until, timeout=45000)
        return {
            "ok": True,
            "url": page.url,
            "title": page.title(),
            "status": response.status if response else None,
        }

    def text(self, selector: Optional[str] = None, max_chars: int = 20000) -> Dict[str, Any]:
        page = self._ensure()
        if selector:
            content = page.locator(selector).inner_text(timeout=10000)
        else:
            content = page.locator("body").inner_text(timeout=10000)
        return {"ok": True, "url": page.url, "title": page.title(), "text": content[:max_chars], "truncated": len(content) > max_chars}

    def click(self, selector: str) -> Dict[str, Any]:
        page = self._ensure()
        page.locator(selector).click(timeout=10000)
        return {"ok": True, "url": page.url, "title": page.title()}

    def type(self, selector: str, text: str, press_enter: bool = False) -> Dict[str, Any]:
        page = self._ensure()
        loc = page.locator(selector)
        loc.fill(text, timeout=10000)
        if press_enter:
            loc.press("Enter")
        return {"ok": True, "url": page.url, "title": page.title()}

    def screenshot(self, path: str = "screenshot.png", full_page: bool = True) -> Dict[str, Any]:
        page = self._ensure()
        p = _safe_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(p), full_page=full_page)
        return {"ok": True, "path": str(p.relative_to(WORKDIR)), "url": page.url}

    def html(self, selector: Optional[str] = None, max_chars: int = 20000) -> Dict[str, Any]:
        page = self._ensure()
        content = page.locator(selector).inner_html(timeout=10000) if selector else page.content()
        return {"ok": True, "url": page.url, "title": page.title(), "html": content[:max_chars], "truncated": len(content) > max_chars}

    def evaluate(self, script: str) -> Dict[str, Any]:
        page = self._ensure()
        value = page.evaluate(script)
        return {"ok": True, "url": page.url, "result": value}


BROWSER = BrowserSession()


TOOL_SPECS = {
    "list_dir": {
        "description": "List files/directories inside the sandboxed workspace.",
        "args": {"path": "string, optional, default '.'"},
    },
    "make_dir": {
        "description": "Create a directory inside the sandboxed workspace.",
        "args": {"path": "string"},
    },
    "read_file": {
        "description": "Read a UTF-8 text file inside the sandboxed workspace.",
        "args": {"path": "string", "max_chars": "integer optional"},
    },
    "write_file": {
        "description": "Create, overwrite, or append to a UTF-8 text file inside the sandboxed workspace.",
        "args": {"path": "string", "content": "string", "append": "boolean optional"},
    },
    "delete_path": {
        "description": "Delete a file or directory inside the sandboxed workspace.",
        "args": {"path": "string"},
    },
    "path_info": {
        "description": "Get metadata about a file or directory in the sandbox.",
        "args": {"path": "string optional"},
    },
    "copy_path": {
        "description": "Copy a file or directory inside the sandbox.",
        "args": {"src": "string", "dst": "string", "overwrite": "boolean optional"},
    },
    "move_path": {
        "description": "Move or rename a file or directory inside the sandbox.",
        "args": {"src": "string", "dst": "string", "overwrite": "boolean optional"},
    },
    "search_files": {
        "description": "Find files by glob pattern and optionally text content.",
        "args": {"pattern": "glob string optional", "path": "string optional", "contains": "string optional", "max_results": "integer optional"},
    },
    "replace_in_file": {
        "description": "Replace exact text in a file.",
        "args": {"path": "string", "old": "string", "new": "string", "count": "integer optional"},
    },
    "fetch_url": {
        "description": "Fetch text/HTML/JSON from a URL without using the browser.",
        "args": {"url": "string", "max_chars": "integer optional"},
    },
    "download_file": {
        "description": "Download a URL to a file in the sandbox.",
        "args": {"url": "string", "path": "string", "overwrite": "boolean optional"},
    },
    "read_json": {
        "description": "Read and parse a JSON file in the sandbox.",
        "args": {"path": "string"},
    },
    "write_json": {
        "description": "Write JSON data to a file in the sandbox.",
        "args": {"path": "string", "data": "any JSON value", "indent": "integer optional"},
    },
    "run_python": {
        "description": "Run Python code in the sandbox. Disabled unless ENABLE_CODE_TOOL=1.",
        "args": {"code": "string", "timeout": "integer optional"},
    },
    "run_shell": {
        "description": "Run a shell command in the sandbox. Disabled unless ENABLE_SHELL_TOOL=1.",
        "args": {"command": "string", "timeout": "integer optional"},
    },
    "browser_navigate": {
        "description": "Open a URL in a persistent headless Chromium page.",
        "args": {"url": "string", "wait_until": "load|domcontentloaded|networkidle optional"},
    },
    "browser_text": {
        "description": "Extract visible text from the current page, optionally from a CSS selector.",
        "args": {"selector": "string optional", "max_chars": "integer optional"},
    },
    "browser_click": {
        "description": "Click an element on the current page by CSS selector.",
        "args": {"selector": "string"},
    },
    "browser_type": {
        "description": "Fill an input/textarea by CSS selector, optionally pressing Enter.",
        "args": {"selector": "string", "text": "string", "press_enter": "boolean optional"},
    },
    "browser_screenshot": {
        "description": "Save a screenshot of the current page into the sandboxed workspace.",
        "args": {"path": "string optional", "full_page": "boolean optional"},
    },
    "browser_html": {
        "description": "Get the current page HTML, optionally from a CSS selector.",
        "args": {"selector": "string optional", "max_chars": "integer optional"},
    },
    "browser_evaluate": {
        "description": "Run JavaScript in the current page and return the result.",
        "args": {"script": "string"},
    },
}


def call_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    args = args or {}
    try:
        if name == "list_dir":
            return tool_list_dir(**args)
        if name == "make_dir":
            return tool_make_dir(**args)
        if name == "read_file":
            return tool_read_file(**args)
        if name == "write_file":
            return tool_write_file(**args)
        if name == "delete_path":
            return tool_delete_path(**args)
        if name == "path_info":
            return tool_path_info(**args)
        if name == "copy_path":
            return tool_copy_path(**args)
        if name == "move_path":
            return tool_move_path(**args)
        if name == "search_files":
            return tool_search_files(**args)
        if name == "replace_in_file":
            return tool_replace_in_file(**args)
        if name == "fetch_url":
            return tool_fetch_url(**args)
        if name == "download_file":
            return tool_download_file(**args)
        if name == "read_json":
            return tool_read_json(**args)
        if name == "write_json":
            return tool_write_json(**args)
        if name == "run_python":
            return tool_run_python(**args)
        if name == "run_shell":
            return tool_run_shell(**args)
        if name == "browser_navigate":
            return BROWSER.navigate(**args)
        if name == "browser_text":
            return BROWSER.text(**args)
        if name == "browser_click":
            return BROWSER.click(**args)
        if name == "browser_type":
            return BROWSER.type(**args)
        if name == "browser_screenshot":
            return BROWSER.screenshot(**args)
        if name == "browser_html":
            return BROWSER.html(**args)
        if name == "browser_evaluate":
            return BROWSER.evaluate(**args)
        return {"ok": False, "error": f"Unknown tool: {name}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def tool_specs_json() -> str:
    return json.dumps(TOOL_SPECS, indent=2)
