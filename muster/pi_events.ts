// muster's hooks for pi and omp, loaded per run with `-e` (muster/pi.py). Each event runs `$MUSTER_HOOK <event>`
// with one JSON object on stdin in Claude Code's hook shape, so muster reads it as it reads Claude's hooks.
// Nothing here throws into the agent, not even at load, and a hook still running after 30 s is killed with its
// whole process group, as Claude Code kills a hook at its 30 s timeout (muster/claude.py hook_settings).
import { spawn } from "node:child_process";

const HOOK = process.env.MUSTER_HOOK;
const OMP = process.env.MUSTER_AGENT === "omp";
const TIMEOUT_MS = 30_000;

function hook(event: string, payload: Record<string, unknown>, ctx: any): Promise<void> {
  return new Promise((resolve) => {
    if (!HOOK) return resolve();
    try {
      let session: unknown = null;
      try {
        session = ctx?.sessionManager?.getSessionId?.() ?? null;
      } catch {}
      const cwd = ctx?.cwd ?? process.cwd();
      // detached: the hook leads its own process group, so a timeout kills the shell and muster under it.
      const child = spawn(`${HOOK} ${event}`, { shell: true, detached: true, cwd, stdio: ["pipe", "ignore", "ignore"] });
      const timer = setTimeout(() => {
        try {
          if (child.pid) process.kill(-child.pid, "SIGKILL");
        } catch {}
        resolve();
      }, TIMEOUT_MS);
      const done = () => {
        clearTimeout(timer);
        resolve();
      };
      child.on("error", done);
      child.on("close", done);
      child.stdin?.on("error", () => {});
      child.stdin?.end(JSON.stringify({ ...payload, session_id: session, cwd }));
    } catch {
      resolve();
    }
  });
}

export default function (pi: any) {
  try {
    // Each registration on its own: an event name this pi or omp does not know costs only that event.
    const on = (name: string, run: (e: any, ctx: any) => Promise<void>) => {
      try {
        pi.on(name, async (e: any, ctx: any) => {
          // omp binds extensions again in every subagent; only the main agent speaks for the run.
          if (ctx?.agent?.kind === "sub") return;
          try {
            await run(e ?? {}, ctx);
          } catch {}
        });
      } catch {}
    };
    // omp does not fire "input" in print mode; its "before_agent_start" carries the prompt in both modes.
    if (OMP) on("before_agent_start", (e, ctx) => hook("prompt", { hook_event_name: "UserPromptSubmit", prompt: e.prompt }, ctx));
    else on("input", (e, ctx) => hook("prompt", { hook_event_name: "UserPromptSubmit", prompt: e.text }, ctx));
    on("tool_result", (e, ctx) =>
      hook("prompt", { hook_event_name: "PostToolUse", tool_name: e.toolName, tool_input: e.input }, ctx));
    // pi's idle signal is "agent_settled" ("agent_end" can be followed by a retry); omp's turn end is "session_stop".
    on(OMP ? "session_stop" : "agent_settled", (e, ctx) =>
      hook("stop", { hook_event_name: "Stop", last_assistant_message: e.last_assistant_message }, ctx));
    // Only a quit ends the session. Any other reason (a switch to a new or resumed session) is sent as "clear", which
    // muster ignores as it ignores Claude's /clear: the agent goes on in the same pane. omp's shutdown event has no
    // reason (it reports a switch as session_switch), so for omp every shutdown is a quit (measured 2026-11-29, omp 19.3).
    on("session_shutdown", (e, ctx) =>
      hook("session-end", { hook_event_name: "SessionEnd", reason: OMP || e.reason === "quit" ? "quit" : "clear" }, ctx));
  } catch {}
}
