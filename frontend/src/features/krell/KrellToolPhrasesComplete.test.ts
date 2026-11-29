/**
 * Every tool, parameter and agent limit the engine can put on a Krell card
 * has a plain phrase in `toolPhrases.ts` (M39.24). Contract: KRELL-SIGNAL-20261010.
 *
 * The lists are read from the engine's own files, so a new tool, parameter or
 * limit without a phrase fails here:
 *
 * - core tools: the Tools table in `docs/mcp.md`, which
 *   `tests/test_mcp_stdio_server.py::test_mcp_doc_lists_every_tool_with_its_effect_and_labels`
 *   keeps in step with the engine's tool specs;
 * - Krell's own tools: the `TOOL_*` names in `src/krellbot/agent/krell_loop.py`;
 * - parameters: every `"properties"` of the tool input schemas in
 *   `core.py`, `tools_research.py` and `tools_change.py` (where every tool
 *   that can ask for a confirm is declared);
 * - agent limits: the keys `confirm_limits` in `confirm.py` sends.
 */
import { readFileSync } from "node:fs";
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
function coreTools(): string[] {
  const doc = repoFile("docs/mcp.md");
  const section = doc.split(/^## /m).find((part) => part.startsWith("Tools\n"));
  if (!section) throw new Error("docs/mcp.md has no Tools section");
  return Array.from(section.matchAll(/^\| `([a-z_]+)` \|/gm), (match) => match[1]);
}

/** Krell's own tools: `TOOL_SET_PROFILE = "set_profile"` and the like in krell_loop.py. */
function krellTools(): string[] {
  const source = repoFile("src/krellbot/agent/krell_loop.py");
  return Array.from(source.matchAll(/^TOOL_[A-Z_]+ = "([a-z_]+)"$/gm), (match) => match[1]);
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

/** Every parameter a tool input schema in these engine files declares. */
function schemaParams(): Set<string> {
  const params = new Set<string>();
  for (const path of ["core.py", "tools_research.py", "tools_change.py"]) {
    const source = repoFile(`src/krellbot/agent/${path}`);
    for (const match of source.matchAll(/"properties": \{/g)) {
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
    expect(coreTools()).toEqual(
      expect.arrayContaining(["read", "draft", "validate", "backtest", "compare", "load_candles", "paper_arm"]),
    );
    expect(coreTools()).toEqual(expect.arrayContaining(["pause_entries", "resume_entries", "disarm", "market_snapshot"]));
    expect(krellTools()).toEqual(["set_profile", "highlight", "suggest_replies"]);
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
      ]),
    );
    expect([...confirmLimitKeys()]).toEqual(
      expect.arrayContaining(["max_paper_balance", "max_risk_cap_pct", "require_daily_loss_limit", "max_agent_arms"]),
    );
  });
});

describe("Plain phrases are complete", () => {
  it("has a plain phrase for every tool the engine offers Krell", () => {
    for (const tool of [...coreTools(), ...krellTools()]) {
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
