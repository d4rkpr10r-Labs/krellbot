import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectWizard } from "./ConnectWizard";
import { checkFreeChoice } from "./freeChoice";

const candidates = ["first", "second", "third", "fourth"].map((name) => ({
  id: `org/${name}:free`, providers: [`Host ${name}`],
}));

function engine(results: string[]) {
  const checked: string[] = [];
  let model = candidates[0].id;
  vi.stubGlobal("open", vi.fn());
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const reply = (data: object) => Response.json({ ok: true, ...data });
    if (url.endsWith("/providers")) return reply({ providers: [{ id: "openrouter", signin: "openrouter", label: "OpenRouter" }] });
    if (url.endsWith("/free-models")) return reply({ models: [{id:"org/paid", providers:["P"]}, ...candidates] });
    if (url.endsWith("/signin/openrouter")) {
      model = JSON.parse(String(init.body)).model;
      return reply({ flow_id:"f", authorize_url:"https://openrouter.ai/auth?callback_url=local" });
    }
    if (url.endsWith("/signin/f")) return reply({state:"connected", connection_id:"c"});
    if (url.endsWith("/probe") || init.method === "PATCH") {
      if (init.method === "PATCH") model = JSON.parse(String(init.body)).model;
      checked.push(model);
      const result = results.shift()!;
      const capability = result.startsWith("provider_") ? "failed" : result;
      return reply({ connection:{id:"c",preset:"openrouter",model,capability}, probe:{capability,error:capability === "failed" ? result : null} });
    }
    return reply({ connections:[] });
  }));
  return checked;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(["provider_free_limit","provider_rate_limited","provider_retry_later","provider_auth_failed","provider_data_policy_refused","provider_bad_response"])("stops at %s", async error => {
  const checked = engine([error,"tools"]);
  await checkFreeChoice("c", candidates, () => true);
  expect(checked).toEqual([candidates[0].id]);
});

it("limits fallback to three eligible checks", async () => {
  const checked = engine(["chat_only","provider_upstream_busy","provider_model_busy","tools"]);
  await checkFreeChoice("c", candidates, () => true);
  expect(checked).toEqual(candidates.slice(0,3).map(m => m.id));
});

it("does not change the model after leaving", async () => {
  const checked = engine(["provider_model_busy","tools"]);
  await checkFreeChoice("c", candidates, () => false);
  expect(checked).toEqual([]);
});

it("waits for the free choice and shows the working model and serving company", async () => {
  const checked = engine(["provider_model_busy","tools"]);
  render(<ConnectWizard onConnected={vi.fn()} />);
  const button = await screen.findByTestId("ai-connect-free");
  expect(checked).toEqual([]);
  fireEvent.click(button);
  await waitFor(() => expect(screen.getByTestId("ai-connect-finish")).toBeTruthy(), {timeout:5000});
  expect(checked).toEqual([candidates[0].id,candidates[1].id]);
  expect(screen.getByText(/Host second/).textContent).toContain("org/second:free");
});

it("shows the remote refusal before requesting models or opening a sign-in", async () => {
  const fetch = vi.fn(async () => Response.json({
    ok: true,
    providers: [{ id: "openrouter", signin: "openrouter", signin_unavailable: "Local browser required" }],
  }));
  vi.stubGlobal("fetch", fetch);
  render(<ConnectWizard onConnected={vi.fn()} />);
  expect(await screen.findByText("Local browser required")).toBeTruthy();
  expect(screen.queryByTestId("ai-connect-free")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});
