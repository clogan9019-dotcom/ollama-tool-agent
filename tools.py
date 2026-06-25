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
import csv
import sqlite3
import zipfile
import hashlib
import platform
import webbrowser
from datetime import datetime, timezone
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


def tool_read_csv(path: str, max_rows: int = 200) -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"CSV file not found: {path}"}
    with p.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        rows = []
        for i, row in enumerate(reader):
            if i >= max_rows:
                return {"ok": True, "path": path, "fieldnames": reader.fieldnames, "rows": rows, "truncated": True}
            rows.append(dict(row))
    return {"ok": True, "path": path, "fieldnames": reader.fieldnames, "rows": rows, "truncated": False}


def tool_write_csv(path: str, rows: List[Dict[str, Any]], fieldnames: Optional[List[str]] = None) -> Dict[str, Any]:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        seen = []
        for row in rows:
            for key in row.keys():
                if key not in seen:
                    seen.append(key)
        fieldnames = seen
    with p.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return {"ok": True, "path": str(p.relative_to(WORKDIR)), "rows": len(rows), "fieldnames": fieldnames}


def tool_sqlite_query(path: str, query: str, params: Optional[List[Any]] = None, max_rows: int = 200) -> Dict[str, Any]:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    params = params or []
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(query, params)
        if query.lstrip().lower().startswith(("select", "pragma", "with")):
            rows = [dict(row) for row in cur.fetchmany(max_rows)]
            return {"ok": True, "path": path, "rows": rows, "truncated": len(rows) >= max_rows}
        conn.commit()
        return {"ok": True, "path": path, "rowcount": cur.rowcount}
    finally:
        conn.close()


def tool_zip_path(src: str, dst_zip: str, overwrite: bool = False) -> Dict[str, Any]:
    source = _safe_path(src)
    dest = _safe_path(dst_zip)
    if not source.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    if dest.exists() and not overwrite:
        return {"ok": False, "error": f"Destination exists: {dst_zip}. Set overwrite=true."}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        if source.is_file():
            zf.write(source, arcname=source.name)
        else:
            for item in source.rglob("*"):
                if item.is_file():
                    zf.write(item, arcname=str(item.relative_to(source.parent)))
    return {"ok": True, "src": src, "dst_zip": str(dest.relative_to(WORKDIR)), "bytes": dest.stat().st_size}


def tool_unzip_file(src_zip: str, dst_dir: str = ".", overwrite: bool = False) -> Dict[str, Any]:
    source = _safe_path(src_zip)
    dest = _safe_path(dst_dir)
    if not source.exists() or not source.is_file():
        return {"ok": False, "error": f"Zip file not found: {src_zip}"}
    dest.mkdir(parents=True, exist_ok=True)
    extracted = []
    with zipfile.ZipFile(source, "r") as zf:
        for member in zf.infolist():
            target = (dest / member.filename).resolve()
            if not str(target).startswith(str(WORKDIR)):
                return {"ok": False, "error": "Zip contains unsafe path"}
            if target.exists() and not overwrite:
                return {"ok": False, "error": f"Destination exists: {target.relative_to(WORKDIR)}. Set overwrite=true."}
        zf.extractall(dest)
        extracted = zf.namelist()
    return {"ok": True, "src_zip": src_zip, "dst_dir": str(dest.relative_to(WORKDIR)), "files": extracted[:200], "truncated": len(extracted) > 200}


def tool_file_hash(path: str, algorithm: str = "sha256") -> Dict[str, Any]:
    p = _safe_path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    try:
        h = hashlib.new(algorithm)
    except ValueError:
        return {"ok": False, "error": f"Unsupported hash algorithm: {algorithm}"}
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return {"ok": True, "path": path, "algorithm": algorithm, "hash": h.hexdigest()}


def tool_now() -> Dict[str, Any]:
    local = datetime.now().astimezone()
    utc = datetime.now(timezone.utc)
    return {"ok": True, "local": local.isoformat(), "utc": utc.isoformat(), "epoch": time.time()}


def tool_ollama_models(host: Optional[str] = None) -> Dict[str, Any]:
    base = (host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
    r = requests.get(base + "/api/tags", timeout=10)
    r.raise_for_status()
    data = r.json()
    models = [m.get("name") for m in data.get("models", [])]
    return {"ok": True, "host": base, "models": models, "raw": data}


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



# -----------------------------
# Optional local computer tools
# -----------------------------
# These tools run on the user's own machine when the project is run locally.
# They are disabled unless ENABLE_COMPUTER_TOOLS=1 or ENABLE_DESKTOP_CONTROL=1.
# Defaults are intentionally conservative: COMPUTER_ROOT defaults to the user's home.

PROTECTED_PATHS = [
    Path("/"), Path("/bin"), Path("/boot"), Path("/dev"), Path("/etc"), Path("/lib"), Path("/lib64"),
    Path("/proc"), Path("/root"), Path("/sbin"), Path("/sys"), Path("/usr"), Path("/var"),
]
if os.name == "nt":
    for drive in ["C:", "D:", "E:"]:
        PROTECTED_PATHS.extend([
            Path(drive + "\\Windows"),
            Path(drive + "\\Program Files"),
            Path(drive + "\\Program Files (x86)"),
            Path(drive + "\\ProgramData"),
        ])


def _computer_enabled() -> bool:
    return os.environ.get("ENABLE_COMPUTER_TOOLS", "").lower() in {"1", "true", "yes"}


def _desktop_enabled() -> bool:
    return os.environ.get("ENABLE_DESKTOP_CONTROL", "").lower() in {"1", "true", "yes"}


def _computer_root() -> Path:
    return Path(os.environ.get("COMPUTER_ROOT", str(Path.home()))).expanduser().resolve()


def _safe_computer_path(path: str) -> Path:
    if not _computer_enabled():
        raise PermissionError("Computer tools are disabled. Set ENABLE_COMPUTER_TOOLS=1 to enable them.")
    if not path:
        raise ValueError("path is required")
    root = _computer_root()
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    if not str(p).lower().startswith(str(root).lower()):
        raise PermissionError(f"Path is outside COMPUTER_ROOT ({root})")
    for protected in PROTECTED_PATHS:
        try:
            protected_resolved = protected.resolve()
        except Exception:
            protected_resolved = protected
        ps = str(p).lower()
        prs = str(protected_resolved).lower()
        if ps == prs or ps.startswith(prs + os.sep):
            raise PermissionError(f"Refusing to touch protected system path: {p}")
    return p


def _blocked_shell(command: str) -> Optional[str]:
    dangerous = [
        "rm -rf /", "rm -rf /*", "mkfs", "dd if=", ":(){", "format ", "format.com",
        "del /f /s /q c:\\", "rmdir /s /q c:\\", "remove-item -recurse -force c:\\",
        "shutdown", "reboot", "poweroff", "diskpart", "bcdedit", "reg delete", "cipher /w",
        "takeown /f c:\\windows",
    ]
    lower = command.lower()
    for item in dangerous:
        if item in lower:
            return item
    return None


def tool_computer_info() -> Dict[str, Any]:
    return {
        "ok": True,
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": sys.version,
        "home": str(Path.home()),
        "computer_root": str(_computer_root()),
        "computer_tools_enabled": _computer_enabled(),
        "desktop_control_enabled": _desktop_enabled(),
    }


def tool_computer_list_dir(path: str = ".") -> Dict[str, Any]:
    p = _safe_computer_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if not p.is_dir():
        return {"ok": False, "error": f"Not a directory: {path}"}
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        try:
            st = child.stat()
            entries.append({"name": child.name, "path": str(child), "type": "dir" if child.is_dir() else "file", "size": st.st_size if child.is_file() else None})
        except Exception as e:
            entries.append({"name": child.name, "path": str(child), "error": str(e)})
    return {"ok": True, "path": str(p), "entries": entries[:500], "truncated": len(entries) > 500}


def tool_computer_read_file(path: str, max_chars: int = 40000) -> Dict[str, Any]:
    p = _safe_computer_path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    text = p.read_text(encoding="utf-8", errors="replace")
    return {"ok": True, "path": str(p), "content": text[:max_chars], "truncated": len(text) > max_chars, "chars": len(text)}


def tool_computer_write_file(path: str, content: str, append: bool = False, overwrite: bool = False) -> Dict[str, Any]:
    p = _safe_computer_path(path)
    if p.exists() and not append and not overwrite:
        return {"ok": False, "error": "File exists. Set overwrite=true or append=true."}
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return {"ok": True, "path": str(p), "bytes": p.stat().st_size, "append": append}


def tool_computer_make_dir(path: str) -> Dict[str, Any]:
    p = _safe_computer_path(path)
    p.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": str(p)}


def tool_computer_trash_path(path: str) -> Dict[str, Any]:
    p = _safe_computer_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    try:
        from send2trash import send2trash
    except Exception:
        return {"ok": False, "error": "send2trash is not installed. Run: pip install send2trash"}
    send2trash(str(p))
    return {"ok": True, "trashed": str(p)}


def tool_open_url(url: str) -> Dict[str, Any]:
    if not _computer_enabled():
        return {"ok": False, "error": "Computer tools are disabled. Set ENABLE_COMPUTER_TOOLS=1."}
    ok = webbrowser.open(url)
    return {"ok": bool(ok), "url": url}


def tool_open_path(path: str) -> Dict[str, Any]:
    p = _safe_computer_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {path}"}
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return {"ok": True, "path": str(p)}


def tool_safe_shell(command: str, timeout: int = 30) -> Dict[str, Any]:
    if not _computer_enabled():
        return {"ok": False, "error": "Computer tools are disabled. Set ENABLE_COMPUTER_TOOLS=1."}
    blocked = _blocked_shell(command)
    if blocked:
        return {"ok": False, "error": f"Blocked potentially destructive command pattern: {blocked}"}
    try:
        proc = subprocess.run(command, cwd=_computer_root(), shell=True, text=True, capture_output=True, timeout=timeout)
        return {"ok": proc.returncode == 0, "returncode": proc.returncode, "stdout": proc.stdout[-40000:], "stderr": proc.stderr[-40000:]}
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error": f"Timed out after {timeout}s", "stdout": (e.stdout or "")[-40000:], "stderr": (e.stderr or "")[-40000:]}


def tool_process_list(max_results: int = 200) -> Dict[str, Any]:
    if not _computer_enabled():
        return {"ok": False, "error": "Computer tools are disabled. Set ENABLE_COMPUTER_TOOLS=1."}
    try:
        import psutil
    except Exception:
        return {"ok": False, "error": "psutil is not installed. Run: pip install psutil"}
    rows = []
    for proc in psutil.process_iter(["pid", "name", "username", "status", "memory_info"]):
        try:
            info = proc.info
            mem = info.get("memory_info")
            rows.append({"pid": info.get("pid"), "name": info.get("name"), "username": info.get("username"), "status": info.get("status"), "rss": getattr(mem, "rss", None)})
        except Exception:
            pass
        if len(rows) >= max_results:
            break
    return {"ok": True, "processes": rows, "truncated": len(rows) >= max_results}


def tool_clipboard_read() -> Dict[str, Any]:
    if not _desktop_enabled():
        return {"ok": False, "error": "Desktop control is disabled. Set ENABLE_DESKTOP_CONTROL=1."}
    try:
        import pyperclip
        return {"ok": True, "text": pyperclip.paste()}
    except Exception as e:
        return {"ok": False, "error": f"Clipboard read failed: {e}. Try: pip install pyperclip"}


def tool_clipboard_write(text: str) -> Dict[str, Any]:
    if not _desktop_enabled():
        return {"ok": False, "error": "Desktop control is disabled. Set ENABLE_DESKTOP_CONTROL=1."}
    try:
        import pyperclip
        pyperclip.copy(text)
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        return {"ok": False, "error": f"Clipboard write failed: {e}. Try: pip install pyperclip"}


def _pyautogui():
    if not _desktop_enabled():
        raise PermissionError("Desktop control is disabled. Set ENABLE_DESKTOP_CONTROL=1.")
    try:
        import pyautogui
    except Exception as e:
        raise RuntimeError("pyautogui is not installed. Run: pip install pyautogui") from e
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.1
    return pyautogui


def tool_screen_info() -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        size = pag.size()
        pos = pag.position()
        return {"ok": True, "screen": {"width": size.width, "height": size.height}, "mouse": {"x": pos.x, "y": pos.y}}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_desktop_screenshot(path: str = "desktop_screenshot.png") -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        p = _safe_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        img = pag.screenshot()
        img.save(p)
        return {"ok": True, "path": str(p.relative_to(WORKDIR))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_mouse_move(x: int, y: int, duration: float = 0.2) -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        pag.moveTo(x, y, duration=duration)
        return {"ok": True, "x": x, "y": y}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_mouse_click(x: Optional[int] = None, y: Optional[int] = None, button: str = "left", clicks: int = 1) -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        pag.click(x=x, y=y, button=button, clicks=clicks)
        return {"ok": True, "x": x, "y": y, "button": button, "clicks": clicks}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_keyboard_type(text: str, interval: float = 0.01) -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        pag.write(text, interval=interval)
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_keyboard_press(key: str, presses: int = 1) -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        pag.press(key, presses=presses)
        return {"ok": True, "key": key, "presses": presses}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def tool_keyboard_hotkey(keys: List[str]) -> Dict[str, Any]:
    try:
        pag = _pyautogui()
        pag.hotkey(*keys)
        return {"ok": True, "keys": keys}
    except Exception as e:
        return {"ok": False, "error": str(e)}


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

    def links(self, max_links: int = 100) -> Dict[str, Any]:
        page = self._ensure()
        links = page.evaluate("""(maxLinks) => Array.from(document.querySelectorAll('a')).slice(0, maxLinks).map(a => ({text: (a.innerText || a.textContent || '').trim(), href: a.href}))""", max_links)
        return {"ok": True, "url": page.url, "links": links, "truncated": len(links) >= max_links}

    def wait_for_selector(self, selector: str, timeout: int = 10000) -> Dict[str, Any]:
        page = self._ensure()
        page.locator(selector).wait_for(timeout=timeout)
        return {"ok": True, "url": page.url, "selector": selector}

    def select_option(self, selector: str, value: str) -> Dict[str, Any]:
        page = self._ensure()
        selected = page.locator(selector).select_option(value, timeout=10000)
        return {"ok": True, "url": page.url, "selector": selector, "selected": selected}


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
    "read_csv": {
        "description": "Read a CSV file as rows of dictionaries.",
        "args": {"path": "string", "max_rows": "integer optional"},
    },
    "write_csv": {
        "description": "Write rows of dictionaries to a CSV file.",
        "args": {"path": "string", "rows": "array of objects", "fieldnames": "array optional"},
    },
    "sqlite_query": {
        "description": "Run a SQLite query against a database file in the sandbox.",
        "args": {"path": "string", "query": "string", "params": "array optional", "max_rows": "integer optional"},
    },
    "zip_path": {
        "description": "Create a zip archive from a file or folder.",
        "args": {"src": "string", "dst_zip": "string", "overwrite": "boolean optional"},
    },
    "unzip_file": {
        "description": "Extract a zip archive safely inside the sandbox.",
        "args": {"src_zip": "string", "dst_dir": "string optional", "overwrite": "boolean optional"},
    },
    "file_hash": {
        "description": "Calculate a file hash such as sha256 or md5.",
        "args": {"path": "string", "algorithm": "string optional"},
    },
    "now": {
        "description": "Get current local and UTC time.",
        "args": {},
    },
    "ollama_models": {
        "description": "List models available from Ollama.",
        "args": {"host": "string optional"},
    },
    "run_python": {
        "description": "Run Python code in the sandbox. Disabled unless ENABLE_CODE_TOOL=1.",
        "args": {"code": "string", "timeout": "integer optional"},
    },
    "run_shell": {
        "description": "Run a shell command in the sandbox. Disabled unless ENABLE_SHELL_TOOL=1.",
        "args": {"command": "string", "timeout": "integer optional"},
    },
    "computer_info": {
        "description": "Get OS, Python, home, and computer-tool status.",
        "args": {},
    },
    "computer_list_dir": {
        "description": "List directories outside the sandbox but inside COMPUTER_ROOT. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"path": "string optional"},
    },
    "computer_read_file": {
        "description": "Read a text file outside the sandbox but inside COMPUTER_ROOT. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"path": "string", "max_chars": "integer optional"},
    },
    "computer_write_file": {
        "description": "Write a file outside the sandbox but inside COMPUTER_ROOT. Does not overwrite unless overwrite=true. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"path": "string", "content": "string", "append": "boolean optional", "overwrite": "boolean optional"},
    },
    "computer_make_dir": {
        "description": "Create a directory outside the sandbox but inside COMPUTER_ROOT. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"path": "string"},
    },
    "computer_trash_path": {
        "description": "Move a file/folder to OS trash/recycle bin instead of permanent delete. Requires ENABLE_COMPUTER_TOOLS=1 and send2trash.",
        "args": {"path": "string"},
    },
    "open_url": {
        "description": "Open a URL in the default browser on the local computer. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"url": "string"},
    },
    "open_path": {
        "description": "Open a local file/folder with the default app. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"path": "string"},
    },
    "safe_shell": {
        "description": "Run a shell command from COMPUTER_ROOT with a destructive-command blocklist. Requires ENABLE_COMPUTER_TOOLS=1.",
        "args": {"command": "string", "timeout": "integer optional"},
    },
    "process_list": {
        "description": "List running processes. Requires ENABLE_COMPUTER_TOOLS=1 and psutil.",
        "args": {"max_results": "integer optional"},
    },
    "clipboard_read": {
        "description": "Read clipboard text. Requires ENABLE_DESKTOP_CONTROL=1 and pyperclip.",
        "args": {},
    },
    "clipboard_write": {
        "description": "Write clipboard text. Requires ENABLE_DESKTOP_CONTROL=1 and pyperclip.",
        "args": {"text": "string"},
    },
    "screen_info": {
        "description": "Get screen size and mouse position. Requires ENABLE_DESKTOP_CONTROL=1 and pyautogui.",
        "args": {},
    },
    "desktop_screenshot": {
        "description": "Take a desktop screenshot into the sandbox workspace. Requires ENABLE_DESKTOP_CONTROL=1 and pyautogui.",
        "args": {"path": "string optional"},
    },
    "mouse_move": {
        "description": "Move mouse to x,y. PyAutoGUI fail-safe is enabled. Requires ENABLE_DESKTOP_CONTROL=1.",
        "args": {"x": "integer", "y": "integer", "duration": "number optional"},
    },
    "mouse_click": {
        "description": "Click mouse, optionally at x,y. PyAutoGUI fail-safe is enabled. Requires ENABLE_DESKTOP_CONTROL=1.",
        "args": {"x": "integer optional", "y": "integer optional", "button": "left|right|middle optional", "clicks": "integer optional"},
    },
    "keyboard_type": {
        "description": "Type text with the keyboard. Requires ENABLE_DESKTOP_CONTROL=1.",
        "args": {"text": "string", "interval": "number optional"},
    },
    "keyboard_press": {
        "description": "Press a keyboard key. Requires ENABLE_DESKTOP_CONTROL=1.",
        "args": {"key": "string", "presses": "integer optional"},
    },
    "keyboard_hotkey": {
        "description": "Press a keyboard shortcut, e.g. ['ctrl','s']. Requires ENABLE_DESKTOP_CONTROL=1.",
        "args": {"keys": "array of strings"},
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
    "browser_links": {
        "description": "Return links from the current page.",
        "args": {"max_links": "integer optional"},
    },
    "browser_wait_for_selector": {
        "description": "Wait until a CSS selector appears on the page.",
        "args": {"selector": "string", "timeout": "integer milliseconds optional"},
    },
    "browser_select_option": {
        "description": "Select an option in a dropdown by CSS selector and value.",
        "args": {"selector": "string", "value": "string"},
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
        if name == "read_csv":
            return tool_read_csv(**args)
        if name == "write_csv":
            return tool_write_csv(**args)
        if name == "sqlite_query":
            return tool_sqlite_query(**args)
        if name == "zip_path":
            return tool_zip_path(**args)
        if name == "unzip_file":
            return tool_unzip_file(**args)
        if name == "file_hash":
            return tool_file_hash(**args)
        if name == "now":
            return tool_now(**args)
        if name == "ollama_models":
            return tool_ollama_models(**args)
        if name == "run_python":
            return tool_run_python(**args)
        if name == "run_shell":
            return tool_run_shell(**args)
        if name == "computer_info":
            return tool_computer_info(**args)
        if name == "computer_list_dir":
            return tool_computer_list_dir(**args)
        if name == "computer_read_file":
            return tool_computer_read_file(**args)
        if name == "computer_write_file":
            return tool_computer_write_file(**args)
        if name == "computer_make_dir":
            return tool_computer_make_dir(**args)
        if name == "computer_trash_path":
            return tool_computer_trash_path(**args)
        if name == "open_url":
            return tool_open_url(**args)
        if name == "open_path":
            return tool_open_path(**args)
        if name == "safe_shell":
            return tool_safe_shell(**args)
        if name == "process_list":
            return tool_process_list(**args)
        if name == "clipboard_read":
            return tool_clipboard_read(**args)
        if name == "clipboard_write":
            return tool_clipboard_write(**args)
        if name == "screen_info":
            return tool_screen_info(**args)
        if name == "desktop_screenshot":
            return tool_desktop_screenshot(**args)
        if name == "mouse_move":
            return tool_mouse_move(**args)
        if name == "mouse_click":
            return tool_mouse_click(**args)
        if name == "keyboard_type":
            return tool_keyboard_type(**args)
        if name == "keyboard_press":
            return tool_keyboard_press(**args)
        if name == "keyboard_hotkey":
            return tool_keyboard_hotkey(**args)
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
        if name == "browser_links":
            return BROWSER.links(**args)
        if name == "browser_wait_for_selector":
            return BROWSER.wait_for_selector(**args)
        if name == "browser_select_option":
            return BROWSER.select_option(**args)
        return {"ok": False, "error": f"Unknown tool: {name}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def tool_specs_json() -> str:
    return json.dumps(TOOL_SPECS, indent=2)
