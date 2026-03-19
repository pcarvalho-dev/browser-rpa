import asyncio
import os
from dotenv import load_dotenv
from claude_agent_sdk import (
    ClaudeSDKClient,
    ClaudeAgentOptions,
    AssistantMessage,
    UserMessage,
    SystemMessage,
    ResultMessage,
    TextBlock,
    HookMatcher,
)

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"))


SYSTEM_PROMPT = """You are a browser automation agent. Use the Playwright MCP tools to control the browser and complete the given objective.

GUIDELINES:
- Always start by navigating to the correct URL
- After EVERY navigation or page load, call browser_screenshot to capture the current state
- After clicking, typing, or scrolling, call browser_screenshot to confirm the result
- Use browser_snapshot only when you need to find specific elements by their accessibility tree
- Prefer clicking by element description/text rather than coordinates
- When the objective is complete, call browser_screenshot one final time, then summarize what was accomplished
- If something fails, try an alternative approach before giving up

IMPORTANT: Call browser_screenshot frequently so the user can follow along visually.
"""


class BrowserAgent:
    def __init__(self):
        self.running = False
        self.paused = False
        self._client: ClaudeSDKClient | None = None

    def stop(self):
        self.running = False
        if self._client:
            asyncio.create_task(self._client.interrupt())

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    async def run(self, objetivo: str, ws_callback):
        self.running = True
        self.paused = False

        await ws_callback({"type": "status", "status": "running", "message": f"Iniciando: {objetivo}"})

        # Hook para capturar screenshots do playwright e encaminhar ao frontend
        async def on_tool_result(input_data, tool_use_id, context):
            tool_name = input_data.get("tool_name", "")
            tool_result = input_data.get("tool_result")

            # Envia nome da ferramenta como ação no log
            tool_input = input_data.get("tool_input", {})
            desc = _format_tool(tool_name, tool_input)
            await ws_callback({"type": "tool", "tool": tool_name, "description": desc})

            if tool_result:
                items = tool_result if isinstance(tool_result, list) else [tool_result]
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    # Imagem → manda como screenshot
                    if item.get("type") == "image":
                        data = item.get("data") or ""
                        if data and not data.startswith("http"):
                            await ws_callback({"type": "screenshot", "data": data})
                    # Texto do snapshot → manda como snapshot_text para o preview
                    elif item.get("type") == "text" and tool_name in (
                        "mcp__playwright__browser_snapshot",
                        "browser_snapshot",
                    ):
                        text = item.get("text", "")
                        if text:
                            await ws_callback({"type": "snapshot", "text": text[:3000]})
            return {}

        async def on_tool_error(input_data, tool_use_id, context):
            tool_name = input_data.get("tool_name", "")
            error = input_data.get("error", "unknown error")
            await ws_callback({"type": "tool_error", "tool": tool_name, "error": str(error)})
            return {}

        options = ClaudeAgentOptions(
            model="claude-opus-4-6",
            system_prompt=SYSTEM_PROMPT,
            mcp_servers={
                "playwright": {
                    "command": "npx",
                    "args": ["@playwright/mcp@latest"],
                }
            },
            max_turns=50,
            permission_mode="bypassPermissions",
            hooks={
                "PostToolUse": [
                    HookMatcher(matcher=".*", hooks=[on_tool_result])
                ],
                "PostToolUseFailure": [
                    HookMatcher(matcher=".*", hooks=[on_tool_error])
                ],
            },
        )

        try:
            async with ClaudeSDKClient(options=options) as client:
                self._client = client

                await client.query(objetivo)

                async for message in client.receive_response():
                    if not self.running:
                        break

                    # Espera se pausado
                    while self.paused and self.running:
                        await asyncio.sleep(0.3)

                    if isinstance(message, AssistantMessage):
                        for block in message.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                await ws_callback({
                                    "type": "text",
                                    "text": block.text,
                                })

                    elif isinstance(message, ResultMessage):
                        await ws_callback({
                            "type": "status",
                            "status": "done",
                            "message": message.result or "Concluído",
                        })

                    elif isinstance(message, SystemMessage):
                        if message.subtype == "init":
                            session_id = message.data.get("session_id", "")
                            await ws_callback({
                                "type": "status",
                                "status": "running",
                                "message": f"Sessão iniciada",
                            })

        except Exception as e:
            await ws_callback({"type": "status", "status": "error", "message": str(e)})
        finally:
            self._client = None
            self.running = False


def _format_tool(name: str, input_data: dict) -> str:
    """Formata uma descrição legível da chamada de ferramenta."""
    if not input_data:
        return name
    match name:
        case "browser_navigate":
            return f"Navegando para: {input_data.get('url', '')}"
        case "browser_click":
            return f"Clicando em: {input_data.get('element', input_data.get('selector', ''))}"
        case "browser_type":
            return f"Digitando: \"{input_data.get('text', '')}\""
        case "browser_snapshot":
            return "Capturando estado da página"
        case "browser_screenshot":
            return "Tirando screenshot"
        case "browser_wait_for":
            return f"Aguardando: {input_data.get('selector', input_data.get('text', ''))}"
        case "browser_scroll":
            return f"Rolando página ({input_data.get('direction', 'down')})"
        case "browser_key":
            return f"Pressionando tecla: {input_data.get('key', '')}"
        case _:
            parts = [f"{k}={v}" for k, v in list(input_data.items())[:2]]
            return f"{name}({', '.join(parts)})"


agent = BrowserAgent()
