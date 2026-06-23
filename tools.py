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
from pathlib import Path
from typing import Any, Dict, Optional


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
        return {"ok": False, "error": f"Unknown tool: {name}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def tool_specs_json() -> str:
    return json.dumps(TOOL_SPECS, indent=2)
