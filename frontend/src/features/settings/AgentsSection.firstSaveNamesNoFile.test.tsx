/**
 * The first Save on a home with no user-policy.json (D17, M46.F13).
 *
 * The engine writes only what the person changed when a save names the read
 * it was made from. So on a home with no policy file the editor must send the
 * read's `"absent"` digest, and live and key export exactly as the engine
 * reported them, for the engine to leave `allow_live` unset in the file.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentsSection } from "./AgentsSection";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Json = Record<string, unknown>;

const NO_FILE_POLICY = {
  schema_version: "2",
  allow_paper_arm: true,
  allow_live: true,
  allow_key_export: false,
  agents: {
    allowed_venues: null,
    allowed_pairs: null,
    max_paper_balance: "10000",
    max_risk_cap_pct: "100",
    require_daily_loss_limit: true,
    max_agent_arms: 3,
    krell_allow_pause_resume: true,
    krell_allow_disarm: true,
    mcp_allow_pause_resume: false,
    mcp_allow_disarm: false,
    token_budget_per_conversation: 250000,
    token_budget_per_month: 2500000,
  },
};

const SETUP = {
  schema_version: "1",
  ok: true,
  effect: "unchanged",
  command: "krellbot",
  args: ["mcp"],
  env: {},
  claude_code: "claude mcp add krellbot -- krellbot mcp",
};

function serveNoPolicyFile(): Json[] {
  const puts: Json[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const json = (body: unknown): Response =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      if (path === "/api/v1/agents/mcp-setup") return json(SETUP);
      if (path !== "/api/v1/user-policy") throw new Error(`unexpected ${path}`);
      if ((init?.method ?? "GET") === "GET") {
        return json({
          schema_version: "1",
          ok: true,
          effect: "unchanged",
          code: "ok",
          path: "user-policy.json",
          policy: NO_FILE_POLICY,
          digest: "absent",
        });
      }
      const sent = JSON.parse(String(init?.body)) as Json;
      puts.push(sent);
      return json({
        schema_version: "1",
        ok: true,
        code: "user_policy_updated",
        message: "user policy updated",
        effect: "changed",
        policy: sent.policy,
        digest: "written-1",
      });
    }),
  );
  return puts;
}

it("names the absent file and sends live back as read, so the engine leaves allow_live unset", async () => {
  const puts = serveNoPolicyFile();
  render(<AgentsSection />);
  const balance = (await screen.findByLabelText(
    /largest paper balance/i,
  )) as HTMLInputElement;

  fireEvent.change(balance, { target: { value: "5000" } });
  fireEvent.click(screen.getByRole("button", { name: /save limits/i }));
  await screen.findByText("Saved.");

  expect(puts).toHaveLength(1);
  expect(puts[0].expected_digest).toBe("absent");
  const sent = puts[0].policy as Json;
  expect(sent.allow_live).toBe(NO_FILE_POLICY.allow_live);
  expect(sent.allow_key_export).toBe(NO_FILE_POLICY.allow_key_export);
  expect(sent.allow_paper_arm).toBe(NO_FILE_POLICY.allow_paper_arm);
  expect((sent.agents as Json).max_paper_balance).toBe("5000");
});
