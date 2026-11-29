/**
 * Settings → Usage (M39.8, owner decision 6): Krell's token counts, today and
 * this month (the local calendar), by model, exactly as the engine's usage
 * route returns them, which is what the provider reported. A call the
 * provider did not report is counted as "not reported", never as zero; the
 * token limits do not count it. No dollar cost, no key or token value.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsView } from "./SettingsView";
import { UsageSection, usageWindowStarts } from "./UsageSection";

vi.mock("../../session", () => ({
  getCsrf: (): string => "test-csrf",
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const n = (value: number): string => new Intl.NumberFormat().format(value);

type Json = Record<string, unknown>;

function group(over: Json = {}): Json {
  return {
    connection_id: "c_aaaaaaaaaaaa",
    connection_label: "OpenAI",
    model_id: "gpt-test",
    input_tokens: 18240,
    output_tokens: 312,
    reported_calls: 2,
    unreported_calls: 0,
    ...over,
  };
}

function usageBody(today: Json[], month: Json[], extra: Json = {}): Json {
  const total = (groups: Json[]) => groups.reduce((sum, g) => sum + Number(g.unreported_calls), 0);
  return {
    schema_version: "1",
    ok: true,
    effect: "unchanged",
    today: { start: 1, unreported_calls: total(today), models: today },
    month: { start: 0, unreported_calls: total(month), models: month },
    budget: {
      conversation_used: 1200,
      conversation_limit: 250000,
      month_used: 41000,
      month_limit: 2500000,
      exhausted: false,
      reason: null,
    },
    ...extra,
  };
}

type Call = { method: string; path: string };

function installFetch(reply: (call: Call) => { status?: number; json: unknown }): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call = { method: init?.method ?? "GET", path: String(input) };
      calls.push(call);
      const { status = 200, json } = reply(call);
      return new Response(JSON.stringify(json), { status, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

function usageCalls(calls: Call[]): Call[] {
  return calls.filter((call) => call.path.startsWith("/api/v1/krell/usage"));
}

describe("Usage windows", () => {
  it("start at local midnight today and at local midnight on the first of this month", () => {
    const now = new Date(2026, 10, 29, 21, 30, 15);
    expect(usageWindowStarts(now)).toEqual({
      todayStart: new Date(2026, 10, 29).getTime() / 1000,
      monthStart: new Date(2026, 10, 1).getTime() / 1000,
    });
    // The first of the month is both.
    const first = new Date(2026, 11, 1, 0, 0, 1);
    expect(usageWindowStarts(first)).toEqual({
      todayStart: new Date(2026, 11, 1).getTime() / 1000,
      monthStart: new Date(2026, 11, 1).getTime() / 1000,
    });
  });

  it("are sent to the engine as whole Unix seconds", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 10, 29, 21, 30, 15));
    const calls = installFetch(() => ({ json: usageBody([], []) }));
    render(<UsageSection enabled />);
    await screen.findByText("No requests today.");
    const { todayStart, monthStart } = usageWindowStarts(new Date(2026, 10, 29, 21, 30, 15));
    expect(usageCalls(calls)).toEqual([
      { method: "GET", path: `/api/v1/krell/usage?today_start=${todayStart}&month_start=${monthStart}` },
    ]);
  });
});

describe("Settings → Usage", () => {
  it("shows today and this month by model: input and output exactly as reported, with locale grouping", async () => {
    installFetch(() => ({
      json: usageBody(
        [group()],
        [group({ input_tokens: 1234567, output_tokens: 89012, reported_calls: 40 }), group({
          connection_id: "c_bbbbbbbbbbbb",
          connection_label: "Anthropic",
          model_id: "claude-test",
          input_tokens: 500,
          output_tokens: 20,
          reported_calls: 1,
        })],
      ),
    }));
    render(<UsageSection enabled />);

    const today = await screen.findByTestId("usage-today");
    const [row] = within(today).getAllByTestId("usage-model");
    expect(within(row).getByTestId("usage-model-name").textContent).toBe("gpt-test");
    expect(within(row).getByTestId("usage-connection").textContent).toBe("OpenAI");
    expect(within(row).getByTestId("usage-input").textContent).toBe(n(18240));
    expect(within(row).getByTestId("usage-output").textContent).toBe(n(312));

    const month = screen.getByTestId("usage-month");
    const rows = within(month).getAllByTestId("usage-model");
    expect(rows.map((r) => within(r).getByTestId("usage-model-name").textContent)).toEqual(["gpt-test", "claude-test"]);
    expect(within(rows[0]).getByTestId("usage-input").textContent).toBe(n(1234567));
    expect(within(rows[0]).getByTestId("usage-output").textContent).toBe(n(89012));
    expect(within(rows[1]).getByTestId("usage-input").textContent).toBe(n(500));
    // Column headers name what the numbers are.
    expect(within(month).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Model",
      "Input tokens",
      "Output tokens",
    ]);
  });

  it("counts calls the provider did not report, and never shows their tokens as zero", async () => {
    installFetch(() => ({
      json: usageBody(
        [group({ unreported_calls: 1 })],
        [
          group({ unreported_calls: 3 }),
          group({
            connection_id: "c_gone",
            connection_label: null,
            model_id: "removed-model",
            input_tokens: null,
            output_tokens: null,
            reported_calls: 0,
            unreported_calls: 2,
          }),
        ],
      ),
    }));
    render(<UsageSection enabled />);

    const today = await screen.findByTestId("usage-today");
    expect(within(today).getByTestId("usage-unreported").textContent).toBe("1 call not reported by the provider");
    const month = screen.getByTestId("usage-month");
    const [kept, gone] = within(month).getAllByTestId("usage-model");
    expect(within(kept).getByTestId("usage-unreported").textContent).toBe("3 calls not reported by the provider");
    expect(within(gone).getByTestId("usage-input").textContent).toBe("Not reported");
    expect(within(gone).getByTestId("usage-output").textContent).toBe("Not reported");
    expect(within(gone).getByTestId("usage-unreported").textContent).toBe("2 calls not reported by the provider");
    // A removed connection has no label; the model id still shows.
    expect(within(gone).queryByTestId("usage-connection")).toBeNull();
    expect(within(month).getByTestId("usage-unreported-total").textContent).toBe(
      "5 calls not reported by the provider",
    );
    expect(gone.textContent).not.toMatch(/\b0\b/);
  });

  it("names rows from before models were recorded plainly", async () => {
    installFetch(() => ({
      json: usageBody([], [group({ connection_id: null, connection_label: null, model_id: null })]),
    }));
    render(<UsageSection enabled />);
    const month = await screen.findByTestId("usage-month");
    expect(within(month).getByTestId("usage-model-name").textContent).toBe("Model not recorded");
    expect(screen.getByTestId("usage-today").textContent).toContain("No requests today.");
  });

  it("says that unreported calls do not count toward the token limits, and shows the limits", async () => {
    installFetch(() => ({ json: usageBody([], []) }));
    render(<UsageSection enabled />);
    await screen.findByText("No requests this month.");
    const limits = screen.getByTestId("usage-limits");
    expect(limits.textContent).toContain("Calls the provider did not report are not counted toward the token limits.");
    const meter = within(limits).getByTestId("krell-budget");
    expect(meter.textContent).toContain(`${n(1200)} of ${n(250000)} tokens`);
    expect(meter.textContent).toContain(`${n(41000)} of ${n(2500000)} tokens`);
  });

  it("never shows a dollar cost, a key or a token value", async () => {
    installFetch(() => ({
      json: usageBody([group({ unreported_calls: 1 })], [group({ unreported_calls: 1 })], {
        // Anything else the engine might send is never drawn.
        api_key: "sk-NEVER-SHOWN",
        cost_usd: 12.5,
      }),
    }));
    render(<UsageSection enabled />);
    await screen.findByTestId("usage-today");
    const section = screen.getByTestId("settings-section-usage");
    expect(section.textContent).not.toMatch(/\$|cost|price|USD|sk-/i);
  });

  it("waits for the session, and offers Try again when the read fails", async () => {
    let fail = true;
    const calls = installFetch(() =>
      fail
        ? { status: 503, json: { ok: false, code: "krell_store_unavailable", detail: "Krell's store is not readable." } }
        : { json: usageBody([group()], [group()]) },
    );
    const { rerender } = render(<UsageSection enabled={false} />);
    expect(usageCalls(calls)).toHaveLength(0);
    rerender(<UsageSection enabled />);
    expect((await screen.findByRole("alert")).textContent).toContain("Krell's store is not readable.");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findAllByTestId("usage-model")).toHaveLength(2);
    expect(usageCalls(calls)).toHaveLength(2);
  });

  it("refuses a reply it cannot read instead of guessing numbers", async () => {
    installFetch(() => ({
      json: usageBody([group({ input_tokens: "18240" })], []),
    }));
    render(<UsageSection enabled />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not read/i);
    expect(screen.queryByTestId("usage-model")).toBeNull();
  });
});

describe("Settings navigation", () => {
  it("lists Usage and opens it", async () => {
    installFetch((call) =>
      call.path.startsWith("/api/v1/krell/usage") ? { json: usageBody([group()], [group()]) } : { status: 404, json: {} },
    );
    const onSectionChange = vi.fn();
    const { rerender } = render(
      <SettingsView section="agents" onSectionChange={onSectionChange} onNavigate={() => undefined} />,
    );
    const nav = screen.getByTestId("settings-nav-usage");
    expect(nav.textContent).toContain("Usage");
    fireEvent.click(nav);
    expect(onSectionChange).toHaveBeenCalledWith("usage");

    rerender(<SettingsView section="usage" onSectionChange={onSectionChange} onNavigate={() => undefined} />);
    expect(screen.getByTestId("settings-content").getAttribute("data-settings-section")).toBe("usage");
    expect(screen.getByRole("heading", { name: "Usage", level: 2 })).toBeDefined();
    await waitFor(() => expect(screen.getAllByTestId("usage-model").length).toBeGreaterThan(0));
  });
});
