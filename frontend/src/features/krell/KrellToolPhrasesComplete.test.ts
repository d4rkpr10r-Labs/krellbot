/**
 * Every tool, parameter and agent limit the engine can put on a Krell card
 * has a plain phrase in `toolPhrases.ts` (M39.24). Contract: KRELL-SIGNAL-20261010.
 *
 * The lists are read from the engine's own files, so a new tool, parameter or
 * limit without a phrase fails here:
 *
 * - tools: every name the engine's agent files declare (`TOOL_*` constants,
 *   `*_TOOLS` tuples and `ToolSpec(name=…)` in `core.py`, `limits.py`, every
 *   `tools_*.py` and `krell_loop.py`), so a tool offered only to Krell
 *   cannot slip past, plus the Tools table in `docs/mcp.md`, which
 *   `tests/test_mcp_stdio_server.py::test_mcp_doc_lists_every_tool_with_its_effect_and_labels`
 *   keeps in step with the engine's tool specs;
 * - parameters: every `"properties"` dict and every `_schema({…})` call of
 *   the tool input schemas in those files;
 * - agent limits: the keys `confirm_limits` in `confirm.py` sends.
 */
import { readdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  confirmTitle,
  decisionLine,
  hasLimitLabel,
  hasParamLabel,
  hasPhrase,
  limitLabel,
  paramLabel,
  runningLine,
} from "./toolPhrases";

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");

function repoFile(path: string): string {
  return readFileSync(resolve(REPO, path), "utf8");
}

/** A raw engine id on screen: two words joined by an underscore. */
const SNAKE = /[A-Za-z0-9]_[A-Za-z0-9]/;

/** The tool names in the "## Tools" table of docs/mcp.md. */
function mcpDocTools(): string[] {
  const doc = repoFile("docs/mcp.md");
  const section = doc.split(/^## /m).find((part) => part.startsWith("Tools\n"));
  if (!section) throw new Error("docs/mcp.md has no Tools section");
  return Array.from(section.matchAll(/^\| `([a-z_]+)` \|/gm), (match) => match[1]);
}

const AGENT = "src/krellbot/agent";

/** The engine's agent files that declare tools: `core.py`, `limits.py`, every `tools_*.py` and `krell_loop.py`. */
function toolFiles(): string[] {
  const tools = readdirSync(resolve(REPO, AGENT)).filter((name) => /^tools_\w+\.py$/.test(name));
  return ["core.py", "limits.py", "krell_loop.py", ...tools.sort()].map((name) => `${AGENT}/${name}`);
}

/**
 * Every tool name the engine's own files declare, so a tool offered only to
 * Krell (not in docs/mcp.md) cannot slip past: `TOOL_X = "x"` constants,
 * `X_TOOLS: tuple[str, ...] = ("x", "y")` tuples and `ToolSpec(name="x")`.
 */
function engineTools(): Set<string> {
  const names = new Set<string>();
  for (const path of toolFiles()) {
    const source = repoFile(path);
    for (const match of source.matchAll(/^TOOL_[A-Z_]+ = "([a-z_]+)"$/gm)) names.add(match[1]);
    for (const match of source.matchAll(/^[A-Z_]+_TOOLS: tuple\[str, \.\.\.\] = \(([^)]*)\)/gm)) {
      for (const name of match[1].matchAll(/"([a-z_]+)"/g)) names.add(name[1]);
    }
    for (const match of source.matchAll(/ToolSpec\(\s*name="([a-z_]+)"/g)) names.add(match[1]);
  }
  return names;
}

/** Every tool Krell can call: the engine's own declarations and the MCP table. */
function allTools(): Set<string> {
  return new Set([...engineTools(), ...mcpDocTools()]);
}

/** The index just past the Python string literal that opens at `start`. */
function skipString(text: string, start: number): number {
  const quote = text[start];
  for (let i = start + 1; i < text.length; i += 1) {
    if (text[i] === "\\") i += 1;
    else if (text[i] === quote) return i + 1;
  }
  throw new Error("unclosed string");
}

/**
 * The keys of the Python dict literal that opens at `text[open] === "{"`, at
 * its own level only. A `**name()` spread at that level is expanded from the
 * dict `name` returns in the same file.
 */
function dictKeys(text: string, open: number): string[] {
  const keys: string[] = [];
  let depth = 0;
  for (let i = open; i < text.length; ) {
    const ch = text[i];
    if (ch === '"' || ch === "'") {
      const end = skipString(text, i);
      if (depth === 1 && /^\s*:/.test(text.slice(end, end + 8))) keys.push(text.slice(i + 1, end - 1));
      i = end;
      continue;
    }
    if (depth === 1 && text.startsWith("**", i)) {
      const spread = /^\*\*([A-Za-z_]+)\(\)/.exec(text.slice(i));
      if (spread) keys.push(...returnedDictKeys(text, spread[1]));
    }
    if ("{[(".includes(ch)) depth += 1;
    else if ("}])".includes(ch)) {
      depth -= 1;
      if (depth === 0) return keys;
    }
    i += 1;
  }
  throw new Error("unclosed dict");
}

function returnedDictKeys(text: string, fn: string): string[] {
  const def = text.indexOf(`def ${fn}(`);
  const open = text.indexOf("return {", def);
  if (def < 0 || open < 0) throw new Error(`no dict returned by ${fn}`);
  return dictKeys(text, open + "return ".length);
}

/**
 * Every parameter a core tool's input schema declares: each `"properties":
 * {…}` literal and each `_schema({…})` call (the read tools build their
 * schemas that way). Krell's own tools in `krell_loop.py` run there, never
 * through the core's confirm step, so no confirm card can show their params.
 */
function schemaParams(): Set<string> {
  const params = new Set<string>();
  for (const path of toolFiles().filter((file) => !file.endsWith("/krell_loop.py"))) {
    const source = repoFile(path);
    for (const match of source.matchAll(/"properties": \{|\b_schema\(\s*\{/g)) {
      for (const key of dictKeys(source, (match.index ?? 0) + match[0].length - 1)) params.add(key);
    }
  }
  return params;
}

/** The keys `confirm_limits` returns for any tool. */
function confirmLimitKeys(): Set<string> {
  const source = repoFile("src/krellbot/agent/confirm.py");
  const start = source.indexOf("def confirm_limits(");
  const body = source.slice(start, source.indexOf("\n\n\n", start));
  return new Set(Array.from(body.matchAll(/"([a-z_]+)":/g), (match) => match[1]));
}

describe("The engine's own lists", () => {
  it("are read in full", () => {
    // If the engine's files change shape, these reads would find less; this keeps the checks below honest.
    const known = [
      ...["read", "draft", "validate", "backtest", "compare", "load_candles", "paper_arm"],
      ...["pause_entries", "resume_entries", "disarm"],
      ...["positions", "journal_recent", "alerts", "unresolved_orders", "market_snapshot", "catalogue", "explain_bar", "tour_step"],
      ...["set_profile", "highlight", "suggest_replies"],
    ];
    // The engine's own files declare every tool, Krell's own included; the MCP table names every core one.
    expect([...engineTools()]).toEqual(expect.arrayContaining(known));
    expect(mcpDocTools()).toEqual(expect.arrayContaining(known.filter((tool) => !["set_profile", "highlight", "suggest_replies"].includes(tool))));
    expect([...schemaParams()]).toEqual(
      expect.arrayContaining([
        "revision_id",
        "revision_ids",
        "pack_path",
        "daily_loss_limit_pct",
        "paper_balance",
        "dataset_csv",
        "holdout_to_ms",
        "replace_disjoint",
        "venue",
        "pair",
        // Read tools, from their `_schema({…})` calls.
        "since",
        "tail",
        "job_id",
        "bar_ts",
      ]),
    );
    expect([...confirmLimitKeys()]).toEqual(
      expect.arrayContaining(["max_paper_balance", "max_risk_cap_pct", "require_daily_loss_limit", "max_agent_arms"]),
    );
  });
});

describe("Plain phrases are complete", () => {
  it("has a plain phrase for every tool the engine offers Krell", () => {
    for (const tool of allTools()) {
      expect(hasPhrase(tool), `${tool} has no phrase in toolPhrases.ts`).toBe(true);
      // A known tool reads as words, never as its quoted id.
      for (const line of [confirmTitle(tool, {}), decisionLine("confirm", tool), decisionLine("decline", tool), runningLine(tool)]) {
        expect(line, `${tool}: ${line}`).not.toMatch(SNAKE);
        expect(line, `${tool}: ${line}`).not.toContain('"');
      }
    }
  });

  it("labels every parameter a confirm card can show in plain words", () => {
    for (const param of schemaParams()) {
      expect(hasParamLabel(param), `${param} has no label in toolPhrases.ts`).toBe(true);
      expect(paramLabel(param), param).not.toMatch(SNAKE);
    }
  });

  it("labels every agent limit a confirm card can show in plain words", () => {
    for (const limit of confirmLimitKeys()) {
      expect(hasLimitLabel(limit), `${limit} has no label in toolPhrases.ts`).toBe(true);
      expect(limitLabel(limit), limit).not.toMatch(SNAKE);
    }
  });
});
