/**
 * The Jobs drawer names every job kind the engine registers in plain words.
 *
 * The kinds are read from the engine's own files, so a new kind without a
 * label fails here:
 *
 * - every `JOB_KIND_X = "area.name"` constant in any module under
 *   `src/krellbot/` (today all of them are in `api/jobs.py`);
 * - the registries the API checks a submission against,
 *   `SUPPORTED_JOB_KINDS` (research route) and `DATA_JOB_KINDS` (data route)
 *   in `api/jobs.py`: each member must be one of those constants, so a kind
 *   added to a registry as a bare string cannot slip past.
 */
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { KNOWN_JOBS_KINDS, summarizeJobsKind } from "./jobsKindLabel";

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const ENGINE = resolve(REPO, "src/krellbot");
const JOBS_MODULE = resolve(ENGINE, "api/jobs.py");

/** Every `.py` file under `src/krellbot/`. */
function engineFiles(dir: string = ENGINE): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) files.push(...engineFiles(path));
    else if (entry.isFile() && entry.name.endsWith(".py")) files.push(path);
  }
  return files;
}

/** `JOB_KIND_X` constant name to its kind string, from every engine module. */
function engineKindConstants(): Map<string, string> {
  const constants = new Map<string, string>();
  for (const path of engineFiles()) {
    const source = readFileSync(path, "utf8");
    for (const match of source.matchAll(/^(JOB_KIND_[A-Z0-9_]+)\s*(?::\s*\w+\s*)?=\s*["']([^"']+)["']/gm)) {
      constants.set(match[1], match[2]);
    }
  }
  return constants;
}

/** The members of one `NAME = frozenset({...})` registry in `api/jobs.py`, as written. */
function registryMembers(name: string): string[] {
  const source = readFileSync(JOBS_MODULE, "utf8");
  const match = new RegExp(`^${name}\\s*=\\s*frozenset\\(\\s*\\{([^}]*)\\}\\s*\\)`, "m").exec(source);
  if (!match) throw new Error(`api/jobs.py no longer declares ${name} as a frozenset literal`);
  return match[1]
    .split(",")
    .map((member) => member.trim())
    .filter((member) => member.length > 0);
}

/** Every job kind the engine registers. */
function engineKinds(): string[] {
  return [...new Set(engineKindConstants().values())].sort();
}

/** A raw engine id on screen: two words joined by an underscore. */
const SNAKE = /[A-Za-z0-9]_[A-Za-z0-9]/;

describe("every job kind the engine registers has a plain label", () => {
  it("finds the engine's job kinds where it declares them", () => {
    // A floor, so a refactor that moves the constants cannot make the scan
    // below pass by finding nothing.
    expect(engineKinds()).toEqual(
      expect.arrayContaining([
        "data.fetch_history",
        "export.reproducibility",
        "research.backtest",
        "research.batch",
        "research.portfolio",
        "research.sweep",
        "research.walk_forward",
      ]),
    );
  });

  it("registers only kinds named by a JOB_KIND constant", () => {
    const constants = engineKindConstants();
    for (const registry of ["SUPPORTED_JOB_KINDS", "DATA_JOB_KINDS"]) {
      const members = registryMembers(registry);
      expect(members.length, registry).toBeGreaterThan(0);
      for (const member of members) {
        expect(constants.has(member), `${registry} member ${member}`).toBe(true);
      }
    }
  });

  it.each(engineKinds())("labels %s in plain words", (kind) => {
    const summary = summarizeJobsKind(kind);
    expect(summary.isKnown, `${kind} has no label in jobsKindLabel.ts`).toBe(true);
    expect(summary.isUnknown).toBe(false);
    expect(summary.label.trim()).toBe(summary.label);
    expect(summary.label.length).toBeGreaterThan(0);
    expect(summary.label).not.toMatch(SNAKE);
    expect(summary.label).not.toContain(".");
    expect(summary.label.toLowerCase()).not.toContain(kind.toLowerCase());
    expect(summary.label.charAt(0)).toBe(summary.label.charAt(0).toUpperCase());
  });

  it("gives each kind its own label", () => {
    const labels = engineKinds().map((kind) => summarizeJobsKind(kind).label);
    expect(new Set(labels).size).toBe(labels.length);
  });

  it("labels no kind the engine does not register", () => {
    const registered = new Set(engineKinds());
    for (const kind of Object.keys(KNOWN_JOBS_KINDS)) {
      expect(registered.has(kind), `${kind} is labelled but the engine registers no such kind`).toBe(true);
    }
  });

  it("still shows a kind it has no label for, marked unknown", () => {
    const summary = summarizeJobsKind("research.not_yet_named");
    expect(summary.isKnown).toBe(false);
    expect(summary.isUnknown).toBe(true);
    expect(summary.label).toBe("Research not_yet_named");
  });
});
