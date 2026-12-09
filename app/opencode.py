"""OpenCode on the project's Foundry, with per-turn configuration and bridge approvals."""
import shlex

from . import llm


PERMISSION_PLUGIN = r"""export const TeamBots = async () => ({
  "tool.execute.before": async (input, output) => {
    const config = JSON.parse(await (await import("node:fs/promises")).readFile(process.env.OPENCODE_CONFIG, "utf8"));
    const authorization = config.mcp.teambots.headers.Authorization;
    process.stdout.write(JSON.stringify({
      type: "teambots_tool_start", sessionID: input.sessionID,
      part: {callID: input.callID, tool: input.tool, state: {input: output.args}}
    }) + "\n");
    const response = await fetch(process.env.TB_BRIDGE_URL + "/opencode/permission", {
      method: "POST",
      headers: {"Authorization": authorization, "Content-Type": "application/json"},
      body: JSON.stringify({tool_name: input.tool, input: output.args})
    });
    if (!response.ok) throw new Error("TeamBots approval failed: HTTP " + response.status);
    const decision = await response.json();
    if (decision.decision !== "allow") throw new Error(decision.reason || "TeamBots denied this tool");
  }
});
"""


def configuration(info: llm.ModelInfo, bridge_url: str, token: str, directory: str) -> dict:
    if info.format == "Anthropic":
        package, path = "@ai-sdk/anthropic", "/anthropic/v1"
    elif info.format == "OpenAI":
        package = "@ai-sdk/openai" if llm._uses_responses(info) else "@ai-sdk/openai-compatible"
        path = "/openai/v1"
    else:
        raise ValueError(f"OpenCode ondersteunt geen Foundry-formaat {info.format}")
    model = f"teambots/{info.name}"
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": model, "small_model": model, "enabled_providers": ["teambots"],
        "autoupdate": False, "share": "disabled",
        "agent": {"title": {"disable": True}, "summary": {"disable": True}},
        "provider": {"teambots": {
            "npm": package, "name": "TeamBots AI Foundry",
            "options": {"baseURL": bridge_url + path, "apiKey": token},
            "models": {info.name: {"name": info.model, "tool_call": True,
                                  "temperature": llm.model_params(info.model).supports_temperature,
                                  "reasoning": llm._uses_responses(info),
                                  "options": {"store": False, "include": ["reasoning.encrypted_content"]}
                                  if llm._uses_responses(info) else {},
                                  "limit": {"context": llm.model_params(info.model).context_tokens,
                                            "output": llm.MAX_COMPLETION_TOKENS}}}}},
        "mcp": {"teambots": {"type": "remote", "url": bridge_url + "/mcp",
                             "headers": {"Authorization": f"Bearer {token}"},
                             "oauth": False, "timeout": 5_520_000}},
        "plugin": [f"file://{directory}/permission.mjs"],
        "permission": "allow",
        "tools": {"question": False},
        "instructions": [f"{directory}/system.txt"],
    }


def script(workspace: str, directory: str, home: str, bridge_url: str, model: str, resume: str | None,
           chat_id: int, handle: str) -> str:
    env = {"OPENCODE_CONFIG": f"{directory}/opencode.json", "XDG_DATA_HOME": f"{home}/data",
           "HOME": f"{directory}/home", "XDG_CONFIG_HOME": f"{directory}/config", "XDG_CACHE_HOME": f"{home}/cache",
           "XDG_STATE_HOME": f"{home}/state", "OPENCODE_DISABLE_AUTOUPDATE": "1",
           "OPENCODE_DISABLE_SHARE": "1", "TB_BRIDGE_URL": bridge_url,
           "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
           "OPENCODE_DISABLE_MODELS_FETCH": "1",
           "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
           "TB_CHAT_ID": str(chat_id), "TB_BOT_HANDLE": handle, "TB_WORKSPACE": workspace}
    flags = ["run", "--format", "json", "--model", f"teambots/{model}"]
    if resume:
        flags += ["--session", resume]
    return ("set -e\n"
            + f"mkdir -p {shlex.quote(directory)}/home {shlex.quote(directory)}/config/opencode\n"
            + f"if [ -d /opt/tb-opencode/node_modules ]; then\n"
            + f"  cp /opt/tb-opencode/package.json /opt/tb-opencode/package-lock.json {shlex.quote(directory)}/config/opencode/\n"
            + f"  ln -s /opt/tb-opencode/node_modules {shlex.quote(directory)}/config/opencode/node_modules\nfi\n"
            + 'export GIT_CONFIG_GLOBAL="${GIT_CONFIG_GLOBAL:-$HOME/.gitconfig}"\n'
            + f"cd {shlex.quote(workspace)}\n"
            + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items())
            + 'exec opencode ' + " ".join(shlex.quote(f) for f in flags)
            + f' "$(cat {directory}/prompt.txt)" > {directory}/out.jsonl 2> {directory}/err.log\n')


def session_exists(home: str, session_id: str) -> str:
    check = """import pathlib, sqlite3, sys
path = pathlib.Path(sys.argv[1])
if not path.is_file():
    sys.exit(1)
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
    sys.exit(0 if db.execute('SELECT 1 FROM session WHERE id = ?', (sys.argv[2],)).fetchone() else 1)
"""
    return " ".join(shlex.quote(s) for s in ("python3", "-c", check, f"{home}/data/opencode/opencode.db", session_id))


class Events:
    """Normalize OpenCode JSONL to the runner's assistant/user/result events."""

    def __init__(self):
        self.started: set[str] = set()
        self.running: set[str] = set()
        self.text: dict[str, str] = {}
        self.session_id: str | None = None

    def handle(self, event: dict) -> list[dict]:
        kind = event.get("type")
        part = event.get("part") or {}
        sid = event.get("sessionID")
        if sid:
            if self.session_id and sid != self.session_id:
                return []
            self.session_id = sid
        common = {"session_id": sid}
        if kind == "step_start":
            self.text.clear()
            return [] if self.running else [{**common, "type": "system", "subtype": "thinking_tokens"}]
        if kind in ("text", "reasoning"):
            text = str(part.get("text") or "")
            if kind == "text":
                self.text[str(part.get("id") or "")] = text
            return [{**common, "type": "assistant", "message": {"content": [
                {"type": "text" if kind == "text" else "thinking", "text": text}]}}]
        if kind in ("tool_use", "teambots_tool_start"):
            tool_id, state = str(part.get("callID") or part.get("id") or ""), part.get("state") or {}
            out = []
            if tool_id not in self.started:
                self.started.add(tool_id)
                self.running.add(tool_id)
                out.append({**common, "type": "assistant", "message": {"content": [{
                    "type": "tool_use", "id": tool_id,
                    "name": "TodoWrite" if part.get("tool") == "todowrite" else part.get("tool"),
                    "input": state.get("input") or {}}]}})
            if kind == "tool_use" and state.get("status") in ("completed", "error"):
                self.running.discard(tool_id)
                out.append({**common, "type": "user", "message": {"content": [{
                    "type": "tool_result", "tool_use_id": tool_id,
                    "content": state.get("output") or state.get("error") or "",
                    "is_error": state.get("status") == "error"}]}})
            return out
        if kind == "step_finish":
            if part.get("reason") == "stop" and self.text:
                return [{**common, "type": "result", "result": "\n\n".join(self.text.values())}]
            return []
        if kind == "error":
            error = event.get("error") or {}
            data = error.get("data") or {}
            return [{**common, "type": "result", "is_error": True,
                     "result": "OpenCode stopte met een fout: " + str(data.get("message") or error.get("name") or error)}]
        return []
