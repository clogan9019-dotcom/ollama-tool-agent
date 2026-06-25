#!/usr/bin/env python3
"""
Nice terminal menu for the Ollama Tool Agent.

Run:
    python cli.py

Or install as an editable package if you add your own packaging later.
"""
from __future__ import annotations

import os
import sys
import json
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.prompt import Prompt, Confirm, IntPrompt
    from rich.markdown import Markdown
    from rich.align import Align
    from rich.text import Text
    from rich import box
except ImportError:  # pragma: no cover
    print("Missing dependency: rich")
    print("Install with: pip install -r requirements.txt")
    raise

from agent import run_agent
from tools import WORKDIR, BROWSER, tool_list_dir, tool_read_file, tool_write_file, tool_delete_path, tool_make_dir


console = Console()


@dataclass
class Settings:
    model: str = "llama3.1"
    host: str = "http://localhost:11434"
    max_steps: int = 12
    temperature: float = 0.2
    verbose: bool = False


CONFIG_DIR = Path(os.environ.get("OLLAMA_TOOL_AGENT_CONFIG_DIR", Path.home() / ".ollama_tool_agent"))
CONFIG_FILE = CONFIG_DIR / "settings.json"


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    data = asdict(Settings())

    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key in data:
                    if key in loaded:
                        data[key] = loaded[key]
        except Exception as e:
            print(f"Warning: could not read settings file {CONFIG_FILE}: {e}")

    # Environment variables override saved settings for this run.
    data["model"] = os.environ.get("OLLAMA_MODEL", data["model"])
    data["host"] = os.environ.get("OLLAMA_HOST", data["host"])
    data["max_steps"] = int(os.environ.get("AGENT_MAX_STEPS", data["max_steps"]))
    data["temperature"] = float(os.environ.get("AGENT_TEMPERATURE", data["temperature"]))
    data["verbose"] = _env_bool("AGENT_VERBOSE", bool(data["verbose"]))

    return Settings(
        model=str(data["model"]),
        host=str(data["host"]),
        max_steps=int(data["max_steps"]),
        temperature=float(data["temperature"]),
        verbose=bool(data["verbose"]),
    )


def save_settings() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")


def reset_settings() -> None:
    global settings
    settings = Settings()
    save_settings()


settings = load_settings()


def clear() -> None:
    console.clear()


def header(subtitle: str = "Local Ollama agent with files + headless browser") -> None:
    title = Text("⚙️  Ollama Tool Agent", style="bold cyan")
    panel = Panel(
        Align.center(Text.assemble(title, "\n", Text(subtitle, style="dim"))),
        border_style="bright_blue",
        box=box.DOUBLE,
        padding=(1, 2),
    )
    console.print(panel)


def pause() -> None:
    console.print()
    Prompt.ask("[dim]Press Enter to continue[/dim]", default="")


def check_ollama() -> bool:
    try:
        import requests
        r = requests.get(settings.host.rstrip("/") + "/api/tags", timeout=3)
        return r.ok
    except Exception:
        return False


def status_panel() -> None:
    ollama_ok = check_ollama()
    table = Table.grid(expand=True)
    table.add_column(ratio=1)
    table.add_column(ratio=1)
    table.add_row(
        f"[bold]Model:[/bold] [green]{settings.model}[/green]",
        f"[bold]Ollama:[/bold] {'[green]online[/green]' if ollama_ok else '[red]offline[/red]'}",
    )
    table.add_row(
        f"[bold]Host:[/bold] [cyan]{settings.host}[/cyan]",
        f"[bold]Workspace:[/bold] [cyan]{WORKDIR}[/cyan]",
    )
    table.add_row(
        f"[bold]Max steps:[/bold] {settings.max_steps}",
        f"[bold]Verbose:[/bold] {'yes' if settings.verbose else 'no'}",
    )
    table.add_row(
        f"[bold]Settings:[/bold] [dim]{CONFIG_FILE}[/dim]",
        "",
    )
    console.print(Panel(table, title="Status", border_style="blue", box=box.ROUNDED))


def main_menu() -> str:
    clear()
    header()
    status_panel()

    menu = Table(title="Main Menu", box=box.ROUNDED, border_style="bright_blue", show_header=True, header_style="bold cyan")
    menu.add_column("#", justify="center", style="bold yellow", width=4)
    menu.add_column("Action", style="bold")
    menu.add_column("Description", style="dim")
    menu.add_row("1", "Chat with agent", "Interactive conversation-style task runner")
    menu.add_row("2", "Run one task", "Give the agent a single instruction")
    menu.add_row("3", "Browser task", "Open/use websites with the headless browser")
    menu.add_row("4", "Workspace files", "List, read, create, write, and delete sandbox files")
    menu.add_row("5", "Settings", "Change model, host, steps, verbosity")
    menu.add_row("6", "Setup check", "Check Ollama, Python dependencies, and browser install")
    menu.add_row("7", "Help", "Examples and tool list")
    menu.add_row("0", "Exit", "Quit")
    console.print(menu)
    return Prompt.ask("Choose", choices=["0", "1", "2", "3", "4", "5", "6", "7"], default="1")


def run_task(prompt: str) -> None:
    if not prompt.strip():
        console.print("[red]No prompt entered.[/red]")
        return
    console.print(Panel(prompt, title="Task", border_style="yellow"))
    try:
        with console.status("[bold cyan]Thinking / using tools...[/bold cyan]", spinner="dots"):
            answer = run_agent(
                prompt=prompt,
                model=settings.model,
                host=settings.host,
                max_steps=settings.max_steps,
                temperature=settings.temperature,
                verbose=settings.verbose,
            )
    except Exception as e:
        console.print(Panel(f"[red]{type(e).__name__}: {e}[/red]", title="Error", border_style="red"))
        return
    console.print(Panel(Markdown(answer), title="Agent", border_style="green"))


def chat_mode() -> None:
    clear()
    header("Chat mode — type exit to return to the menu")
    console.print("[dim]Tip: ask it to create/read files or browse a site. Each message is handled as a fresh task.[/dim]\n")
    while True:
        prompt = Prompt.ask("[bold cyan]You[/bold cyan]").strip()
        if prompt.lower() in {"exit", "quit", "back", "menu"}:
            break
        run_task(prompt)


def one_shot_mode() -> None:
    clear()
    header("Run one task")
    examples = [
        "Create a file called notes.txt with a 5 item todo list.",
        "Read notes.txt and summarize it.",
        "Open https://example.com and summarize the page.",
    ]
    console.print(Panel("\n".join(f"• {x}" for x in examples), title="Examples", border_style="blue"))
    prompt = Prompt.ask("Task")
    run_task(prompt)
    pause()


def browser_task_mode() -> None:
    clear()
    header("Browser task")
    console.print("[dim]The agent can navigate, extract text, click, type, and take screenshots.[/dim]")
    url = Prompt.ask("URL to start with", default="https://example.com")
    instruction = Prompt.ask("What should the browser agent do?", default="Summarize the visible page text")
    prompt = f"Open {url} in the headless browser. Then: {instruction}"
    run_task(prompt)
    pause()


def show_workspace_table(path: str = ".") -> None:
    result = tool_list_dir(path)
    if not result.get("ok"):
        console.print(f"[red]{result.get('error')}[/red]")
        return
    table = Table(title=f"Workspace: {path}", box=box.ROUNDED, border_style="blue")
    table.add_column("Name", style="bold")
    table.add_column("Type", justify="center")
    table.add_column("Size", justify="right")
    for entry in result["entries"]:
        icon = "📁" if entry["type"] == "dir" else "📄"
        size = "" if entry["size"] is None else str(entry["size"])
        table.add_row(f"{icon} {entry['name']}", entry["type"], size)
    console.print(table)


def workspace_menu() -> None:
    current = "."
    while True:
        clear()
        header("Workspace file manager")
        console.print(f"[bold]Sandbox root:[/bold] [cyan]{WORKDIR}[/cyan]")
        show_workspace_table(current)
        menu = Table(box=box.SIMPLE, show_header=False)
        menu.add_column("#", style="bold yellow", width=4)
        menu.add_column("Action")
        menu.add_row("1", "Change/list directory")
        menu.add_row("2", "Read file")
        menu.add_row("3", "Write/overwrite file")
        menu.add_row("4", "Append to file")
        menu.add_row("5", "Create directory")
        menu.add_row("6", "Delete file/directory")
        menu.add_row("7", "Ask agent to work with files")
        menu.add_row("0", "Back")
        console.print(menu)
        choice = Prompt.ask("Choose", choices=["0", "1", "2", "3", "4", "5", "6", "7"], default="0")
        if choice == "0":
            break
        if choice == "1":
            current = Prompt.ask("Directory path", default=current)
        elif choice == "2":
            path = Prompt.ask("File path")
            result = tool_read_file(path, max_chars=40000)
            if result.get("ok"):
                console.print(Panel(result["content"] or "[empty]", title=path, border_style="green"))
                if result.get("truncated"):
                    console.print("[yellow]Output truncated.[/yellow]")
            else:
                console.print(f"[red]{result.get('error')}[/red]")
            pause()
        elif choice in {"3", "4"}:
            path = Prompt.ask("File path")
            console.print("Enter content. Finish with a single line containing [bold].end[/bold]")
            lines = []
            while True:
                line = input()
                if line == ".end":
                    break
                lines.append(line)
            result = tool_write_file(path, "\n".join(lines) + ("\n" if lines else ""), append=(choice == "4"))
            console.print("[green]Saved.[/green]" if result.get("ok") else f"[red]{result.get('error')}[/red]")
            pause()
        elif choice == "5":
            path = Prompt.ask("Directory path")
            result = tool_make_dir(path)
            console.print("[green]Created.[/green]" if result.get("ok") else f"[red]{result.get('error')}[/red]")
            pause()
        elif choice == "6":
            path = Prompt.ask("Path to delete")
            if Confirm.ask(f"Really delete {path}?", default=False):
                result = tool_delete_path(path)
                console.print("[green]Deleted.[/green]" if result.get("ok") else f"[red]{result.get('error')}[/red]")
            pause()
        elif choice == "7":
            prompt = Prompt.ask("What should the agent do with files?")
            run_task(prompt)
            pause()


def settings_menu() -> None:
    while True:
        clear()
        header("Settings")
        table = Table(box=box.ROUNDED, border_style="blue")
        table.add_column("#", style="bold yellow", width=4)
        table.add_column("Setting")
        table.add_column("Current", style="cyan")
        table.add_row("1", "Ollama model", settings.model)
        table.add_row("2", "Ollama host", settings.host)
        table.add_row("3", "Max tool steps", str(settings.max_steps))
        table.add_row("4", "Temperature", str(settings.temperature))
        table.add_row("5", "Verbose", str(settings.verbose))
        table.add_row("6", "Save settings now", str(CONFIG_FILE))
        table.add_row("7", "Reset settings", "factory defaults")
        table.add_row("0", "Back", "")
        console.print(table)
        choice = Prompt.ask("Choose", choices=["0", "1", "2", "3", "4", "5", "6", "7"], default="0")
        if choice == "0":
            break
        changed = False
        if choice == "1":
            settings.model = Prompt.ask("Model", default=settings.model)
            changed = True
        elif choice == "2":
            settings.host = Prompt.ask("Host", default=settings.host)
            changed = True
        elif choice == "3":
            settings.max_steps = IntPrompt.ask("Max steps", default=settings.max_steps)
            changed = True
        elif choice == "4":
            settings.temperature = float(Prompt.ask("Temperature", default=str(settings.temperature)))
            changed = True
        elif choice == "5":
            settings.verbose = Confirm.ask("Verbose?", default=settings.verbose)
            changed = True
        elif choice == "6":
            save_settings()
            console.print(f"[green]Settings saved to {CONFIG_FILE}[/green]")
            pause()
        elif choice == "7":
            if Confirm.ask("Reset saved settings to defaults?", default=False):
                reset_settings()
                console.print(f"[green]Settings reset and saved to {CONFIG_FILE}[/green]")
                pause()
        if changed:
            save_settings()
            console.print(f"[green]Saved to {CONFIG_FILE}[/green]")
            pause()


def setup_check() -> None:
    clear()
    header("Setup check")
    table = Table(box=box.ROUNDED, border_style="blue")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Fix")

    table.add_row("Ollama server", "[green]OK[/green]" if check_ollama() else "[red]Missing/offline[/red]", "Run: ollama serve")

    ollama_bin = shutil.which("ollama")
    table.add_row("ollama command", "[green]OK[/green]" if ollama_bin else "[yellow]Not found in PATH[/yellow]", "Install Ollama from https://ollama.com")

    try:
        import requests  # noqa
        table.add_row("requests", "[green]OK[/green]", "")
    except Exception:
        table.add_row("requests", "[red]Missing[/red]", "pip install -r requirements.txt")

    try:
        import rich  # noqa
        table.add_row("rich", "[green]OK[/green]", "")
    except Exception:
        table.add_row("rich", "[red]Missing[/red]", "pip install -r requirements.txt")

    try:
        from playwright.sync_api import sync_playwright
        ok = False
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=True)
            browser.close()
            pw.stop()
            ok = True
        except Exception:
            ok = False
        table.add_row("Playwright Chromium", "[green]OK[/green]" if ok else "[red]Browser missing[/red]", "python -m playwright install chromium")
    except Exception:
        table.add_row("playwright", "[red]Missing[/red]", "pip install -r requirements.txt")

    console.print(table)
    console.print(Panel("If the model is not pulled yet, run: [bold]ollama pull llama3.1[/bold]", border_style="yellow"))
    pause()


def help_screen() -> None:
    clear()
    header("Help")
    md = """
## What this CLI does

This menu wraps the Ollama Tool Agent with a nicer terminal interface.

### Useful prompts

- `Create a file called project/ideas.txt with 10 app ideas.`
- `Read project/ideas.txt and make a summary file called project/summary.md.`
- `Open https://example.com and summarize the text.`
- `Open https://example.com and save a screenshot as example.png.`

### Tools available to the model

- Files: `list_dir`, `make_dir`, `read_file`, `write_file`, `delete_path`
- More files: `path_info`, `copy_path`, `move_path`, `search_files`, `replace_in_file`
- Web: `fetch_url`, `download_file`
- Browser: `browser_navigate`, `browser_text`, `browser_html`, `browser_click`, `browser_type`, `browser_screenshot`, `browser_evaluate`, `browser_links`, `browser_wait_for_selector`, `browser_select_option`
- Data/code: `read_json`, `write_json`, `read_csv`, `write_csv`, `sqlite_query`, `zip_path`, `unzip_file`, `file_hash`, `now`, `ollama_models`, `run_python`, `run_shell`
- Local computer: `computer_info`, `computer_list_dir`, `computer_read_file`, `computer_write_file`, `computer_trash_path`, `open_url`, `open_path`, `safe_shell`, `process_list`
- Desktop: `clipboard_read`, `clipboard_write`, `screen_info`, `desktop_screenshot`, `mouse_move`, `mouse_click`, `keyboard_type`, `keyboard_press`, `keyboard_hotkey`

### Safety

Files are sandboxed inside the workspace folder. The agent is blocked from using absolute paths or `../` to escape it.
"""
    console.print(Panel(Markdown(md), border_style="green"))
    pause()


def main() -> int:
    try:
        while True:
            choice = main_menu()
            if choice == "0":
                clear()
                console.print(Panel("Goodbye 👋", border_style="cyan"))
                break
            if choice == "1":
                chat_mode()
            elif choice == "2":
                one_shot_mode()
            elif choice == "3":
                browser_task_mode()
            elif choice == "4":
                workspace_menu()
            elif choice == "5":
                settings_menu()
            elif choice == "6":
                setup_check()
            elif choice == "7":
                help_screen()
    finally:
        BROWSER.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
