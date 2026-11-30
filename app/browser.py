"""The project computer's browser and screen, for bots and people.

The browser itself runs in the project computer (sandbox/tb-browser): one Chromium with one profile per project,
so a login made there by anyone (person or bot) is shared by the whole project. The app talks to it with
`tb-browser call` (a JSON request on stdin) through the sandbox's `run`, like any other command.

- Checking own work: browser_screenshot (a URL, or the bot's open page) and drawio_render (a .drawio file to PNG)
  return the image straight to the model.
- Operating a site: browser_open, browser_click, browser_type, browser_press, browser_snapshot. Every bot has its
  own tab per chat.
- The screen: off by default. A person (in the app) or a bot (screen tool) turns it on; then the browser runs on a
  virtual display that project members can watch and use in the app (app/api/screen.py).
"""
import json
import time

from . import events
from .sandbox import clean_path
from .tools import IMAGE_LIMIT, ToolImage, workspace_path

BROWSER_TOOLS = {"browser_screenshot", "drawio_render", "browser_open", "browser_click", "browser_type",
                 "browser_press", "browser_snapshot", "screen"}
TIMEOUT = 90  # seconds for one browser action, including starting the browser


def _fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


_TARGET = {"selector": {"type": "string", "description": "CSS or Playwright selector, e.g. `#login`, "
                        "`role=button[name=\"Inloggen\"]`"},
           "text": {"type": "string", "description": "visible text of the element (when no selector)"},
           "label": {"type": "string", "description": "label of a form field (when no selector)"}}

BROWSER_DEFINITIONS = [
    _fn("browser_screenshot", "Take a screenshot with the project's browser and look at it. With url: open that "
        "page in a fresh tab (internet and the project's own web servers such as http://localhost:3000). Without "
        "url: your page from browser_open. Use it to check your own work, e.g. a web page you built.",
        {"url": {"type": "string"},
         "path": {"type": "string", "description": "PNG to save, relative to /workspace (default "
                  "screenshots/<time>.png)"},
         "full_page": {"type": "boolean", "description": "the whole page instead of the visible part"},
         "wait_ms": {"type": "integer", "description": "extra wait after loading, max 10000"}}, []),
    _fn("drawio_render", "Render a .drawio diagram to PNG (offline, same draw.io version as the editor) and look "
        "at it. Use it to check a diagram you made or changed.",
        {"path": {"type": "string", "description": ".drawio file, relative to /workspace"},
         "out": {"type": "string", "description": "PNG to write (default: next to it, same name)"},
         "page": {"type": "integer", "description": "page index for diagrams with several pages, default 0"}},
        ["path"]),
    _fn("browser_open", "Open a URL in your own tab of the project's browser. Returns the title and an "
        "accessibility snapshot (roles and names) to find what to click or fill in. Logins in this browser are "
        "shared with everyone in the project.", {"url": {"type": "string"}}, ["url"]),
    _fn("browser_click", "Click an element on your open page. Returns the new snapshot.", _TARGET, []),
    _fn("browser_type", "Fill in a form field on your open page, optionally followed by Enter.",
        {**_TARGET, "value": {"type": "string", "description": "the text to fill in"},
         "submit": {"type": "boolean", "description": "press Enter afterwards"}}, ["value"]),
    _fn("browser_press", "Press a key on your open page, e.g. Enter, Escape, Tab, ArrowDown, Control+A.",
        {"key": {"type": "string"}}, ["key"]),
    _fn("browser_snapshot", "The URL, title and accessibility snapshot of your open page.", {}, []),
    _fn("screen", "Turn the project computer's screen on or off, or ask its state. With the screen on, the browser "
        "is visible and usable for the project's members in the app (button Scherm), e.g. so someone can log in "
        "or watch along. It costs memory: turn it off when nobody needs it.",
        {"action": {"type": "string", "enum": ["on", "off", "status"]}}, ["action"]),
]

# Opening or acting on a site reaches outside like run_command, so it asks like run_command does. Looking at what
# is already there (an open page, a diagram) does not.
APPROVAL = {"browser_open": "default", "browser_click": "default", "browser_type": "default",
            "browser_press": "default", "browser_snapshot": "never", "drawio_render": "never", "screen": "default"}


def approval_policy(name: str, args: dict) -> str | None:
    if name == "browser_screenshot":
        return "default" if args.get("url") else "never"
    return APPROVAL.get(name)


def tab_key(bot_id: int, chat_id: int | None) -> str:
    return f"bot{int(bot_id)}" + (f"-c{int(chat_id)}" if chat_id else "")


async def call(sandbox, project_id: int, request: dict, timeout: float = TIMEOUT) -> dict:
    """One request to the project's browser; {"ok": False, "error": ...} when it fails."""
    r = await sandbox.run(project_id, ["tb-browser", "call"], json.dumps({**request, "timeout": timeout}).encode(),
                          {}, timeout + 30)
    if r.timed_out:
        return {"ok": False, "error": f"de browser reageerde niet binnen {timeout} s"}
    try:
        return json.loads(r.output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": (r.output.strip() or f"exit {r.exit_code}")[-500:]}


async def set_screen(sandbox, project_id: int, on: bool) -> dict:
    answer = await call(sandbox, project_id, {"op": "screen", "on": on})
    if answer.get("ok"):
        events.publish(project_id, {"type": "screen", "on": bool(answer.get("screen"))})
    return answer


async def screen_status(sandbox, project_id: int) -> dict:
    return await call(sandbox, project_id, {"op": "status"}, 30)


def _path(path: str) -> str:
    return clean_path(workspace_path(path))


def _page_text(answer: dict) -> str:
    text = f"{answer.get('title') or '(geen titel)'} - {answer.get('url')}"
    if answer.get("snapshot"):
        text += "\n\n" + answer["snapshot"]
    return text


async def _image(ctx, path: str, note: str) -> ToolImage | str:
    data = await ctx.sandbox.read_file(ctx.project.id, path)
    if len(data) > IMAGE_LIMIT:
        return f"{note}; te groot om te bekijken ({len(data)} bytes), probeer zonder full_page"
    return ToolImage(path, "image/png", data)


async def execute_browser(ctx, name: str, args: dict):
    """The result of a browser tool, or None when `name` is not one."""
    if name not in BROWSER_TOOLS:
        return None
    pid, key = ctx.project.id, tab_key(ctx.bot.id, ctx.chat.id)
    if name == "screen":
        action = args.get("action") or "status"
        if action == "status":
            answer = await screen_status(ctx.sandbox, pid)
        else:
            answer = await set_screen(ctx.sandbox, pid, action == "on")
        if not answer.get("ok"):
            return f"fout: {answer.get('error')}"
        on = answer.get("screen")
        return ("het scherm staat aan; projectleden zien het in de app onder Scherm" if on
                else "het scherm staat uit")
    if name == "browser_screenshot":
        path = _path(args.get("path") or f"screenshots/{time.strftime('%Y%m%d-%H%M%S')}.png")
        if not path.lower().endswith(".png"):
            return "fout: path moet op .png eindigen"
        req = {"op": "screenshot", "path": path, "key": key, "full_page": bool(args.get("full_page"))}
        if args.get("url"):
            req["url"] = args["url"]
        if args.get("wait_ms"):
            req["wait_ms"] = int(args["wait_ms"])
        answer = await call(ctx.sandbox, pid, req)
        if not answer.get("ok"):
            return f"fout: {answer.get('error')}"
        return await _image(ctx, path, f"screenshot van {answer.get('url')} opgeslagen in {path}")
    if name == "drawio_render":
        src = _path(args["path"])
        if not src.lower().endswith(".drawio"):
            return "fout: path moet een .drawio-bestand zijn"
        out = _path(args.get("out") or src[: -len(".drawio")] + ".png")
        if not out.lower().endswith(".png"):
            return "fout: out moet op .png eindigen"
        answer = await call(ctx.sandbox, pid, {"op": "drawio", "path": src, "out": out,
                                               "page": int(args.get("page") or 0)})
        if not answer.get("ok"):
            return f"fout: {answer.get('error')}"
        return await _image(ctx, out, f"{src} gerenderd naar {out}")
    target = {k: args[k] for k in ("selector", "text", "label") if args.get(k)}
    if name == "browser_open":
        req = {"op": "open", "url": args["url"]}
    elif name == "browser_click":
        req = {"op": "click", **target}
    elif name == "browser_type":
        req = {"op": "type", **target, "value": args.get("value", ""), "submit": bool(args.get("submit"))}
    elif name == "browser_press":
        req = {"op": "press", "key_name": args["key"]}
    else:
        req = {"op": "snapshot"}
    answer = await call(ctx.sandbox, pid, {**req, "key": key})
    if not answer.get("ok"):
        return f"fout: {answer.get('error')}"
    return _page_text(answer)
