"""Tool-free loopback transport for the pinned engine in Pi and Piccolo."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import manager_control
from ..harness.requirements import unique_object
from .process import execute

VERSION = "1.10.0"
PACKAGE = "@earendil-works/pi-coding-agent"


def response(raw, model):
    lines = raw.splitlines()
    if not 1 <= len(lines) <= 4096:
        raise ValueError("Invalid Pi stream length")
    events = [json.loads(line, object_pairs_hook=unique_object) for line in lines]
    if not all(isinstance(e, dict) for e in events):
        raise ValueError("Invalid Pi event")
    kinds = [e.get("type") for e in events]
    fixed = [
        k for k in kinds if k not in ("message_start", "message_update", "message_end")
    ]
    if (
        fixed
        != [
            "session",
            "agent_start",
            "turn_start",
            "turn_end",
            "agent_end",
            "agent_settled",
        ]
        or kinds[-3:] != fixed[-3:]
    ):
        raise ValueError("Incomplete or unexpected Pi events")
    try:
        turn, end, settled = events[-3:]
        messages = [e["message"] for e in events if e["type"] == "message_end"]
        msg = turn["message"]
        content = msg["content"]
        if (
            [m["role"] for m in messages] != ["system", "user", "assistant"]
            or messages != end["messages"]
            or msg != messages[-1]
            or turn["toolResults"] != []
            or settled["aborted"] is not False
            or end["willRetry"] is not False
            or msg["provider"] != "factory-local"
            or msg["model"] != model
            or msg["stopReason"] != "stop"
            or len(content) != 1
            or content[0]["type"] != "text"
            or not isinstance(content[0]["text"], str)
            or any(
                "tool"
                in str(e.get("assistantMessageEvent", {}).get("type", "")).lower()
                for e in events
                if e["type"] == "message_update"
            )
        ):
            raise ValueError("Unconfirmed Pi response")
        usage = msg.get("usage", {})
        totals = {
            target: usage[key]
            for key, target in (
                ("input", "input_tokens"),
                ("output", "output_tokens"),
                ("cacheRead", "cached_input_tokens"),
            )
            if type(usage.get(key)) is int and usage[key] > 0
        }
        return content[0]["text"].encode(), totals or None
    except (KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise ValueError("Malformed Pi response") from None


class LoopbackSession:
    """Run one tool-free turn against an approved local provider."""

    usage = None
    observed_model = None

    def __init__(self, model, *, out, approved):
        self.model = model
        self.out = out
        self.approved = approved

    def _run(self, node, cli, port, system, prompt, timeout):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config"
            config.mkdir()
            provider = dict(
                api="openai-completions",
                baseUrl=f"http://127.0.0.1:{port}/v1",
                apiKey="factory-local",
                models=[dict(id=self.model, name=self.model)],
            )
            (config / "models.json").write_text(
                json.dumps({"providers": {"factory-local": provider}})
            )
            (config / "settings.json").write_text(
                '{"retry":{"enabled":false},"compaction":{"enabled":false}}'
            )
            # Pi can echo the requested model even if the endpoint returned another.
            # Validate the bounded SSE envelope before Pi consumes it.
            (root / "limit.mjs").write_text(r"""import {writeFileSync} from 'node:fs';
const send = globalThis.fetch;
const model = process.env.FACTORY_MODEL;
let used = false;
const guarded = async (url, options) => {
    if (used || (url.url ?? String(url)) !== process.env.FACTORY_COMPLETION)
        throw Error('Unexpected request');
    used = true;
    const request = JSON.parse(options.body);
    if (request.model !== model || request.tools?.length) throw Error('Unexpected binding');
    const response = await send(url, {...options, redirect:'error'});
    if (!response.ok) throw Error('Endpoint error');
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body) {
        if ((size += chunk.length) > 1000000) throw Error('Response limit');
        chunks.push(chunk);
    }
    const bytes = Buffer.concat(chunks);
    const lines = bytes.toString().split(/\r?\n/).filter(line => line.startsWith('data:'));
    if (lines.length > 4096 || lines.pop()?.slice(5).trim() !== '[DONE]') throw Error('Incomplete response');
    let stopped = false;
    for (const line of lines) {
        const event = JSON.parse(line.slice(5));
        if (event.model !== model || event.choices.length > 1) throw Error('Unconfirmed model');
        for (const choice of event.choices) {
            if (stopped || choice.delta.tool_calls || choice.delta.function_call) throw Error('Unexpected action');
            if (choice.finish_reason != null) {
                if (choice.finish_reason !== 'stop') throw Error('Incomplete reply');
                stopped = true;
            }
        }
    }
    if (!stopped) throw Error('Missing stop');
    writeFileSync('observed',model);
    return new Response(bytes,{headers:{'Content-Type':'text/event-stream'}});
};
Object.defineProperty(globalThis,"fetch",{get:()=>guarded,set:()=>{}});""")
            env = dict(
                HOME=tmp,
                TMPDIR=tmp,
                PATH=str(node.parent),
                PI_OFFLINE="1",
                FACTORY_MODEL=self.model,
                FACTORY_COMPLETION=provider["baseUrl"] + "/chat/completions",
            )
            args = [
                node,
                "--import",
                "./limit.mjs",
                cli,
                "--agent-dir",
                config,
                "--offline",
                "--no-approve",
                "--no-context-files",
                "--no-extensions",
                "--no-mcp",
                "--no-tools",
                "--no-skills",
                "--no-prompt-templates",
                "--no-themes",
                "--no-session",
                "--mode",
                "json",
                "--print",
                "--provider",
                "factory-local",
                "--model",
                self.model,
                "--thinking",
                "off",
                "--system-prompt",
                system,
            ]
            manager_control.reserve(self.role)
            raw = execute(args, env, root, prompt.encode(), timeout)
            text, self.usage = response(raw, self.model)
            if (root / "observed").read_text() != self.model:
                raise ValueError("Unconfirmed Pi endpoint model")
            json.loads(text, object_pairs_hook=unique_object)
            self.observed_model = self.model
            return text


def valid_model(model):
    return bool(
        model
        and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", model)
        and model != "active"
    )
