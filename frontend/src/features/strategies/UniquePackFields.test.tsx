import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ImportPredictionPack } from "../markets/PredictionPack";
import { Editor } from "./Editor";
import examples from "./paperPlanExamples.json";

afterEach(cleanup);

const editor = () => {
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  render(<Editor client={client}/>);
  return client;
};

const duplicate = JSON.stringify(examples.basket).replace('"symbol":', '"symbol":"PRIVATE","sy\\u006dbol":');

it("keeps duplicate basket targets out of the editor on file import", async () => {
  const client = editor();
  const input = screen.getByLabelText(/import pack file/i);
  fireEvent.change(input, {target:{files:[new File([duplicate], "plan.json")]}});
  expect((await screen.findByTestId("editor-import-error")).textContent).toContain("Invalid JSON");
  expect((screen.getByLabelText(/raw json/i) as HTMLTextAreaElement).value).toBe("");
  expect(client.create).not.toHaveBeenCalled();
});

it("rejects ambiguous hand edits before save", () => {
  const client = editor();
  fireEvent.change(screen.getByLabelText(/raw json/i), {target:{value:duplicate}});
  fireEvent.click(screen.getByRole("button", { name:"Save" }));
  expect(client.create).not.toHaveBeenCalled();
  expect(screen.getByTestId("editor-import-error").textContent).toContain("Invalid JSON");
});

it("prevents a second, escaped max_loss value from replacing the reviewed loss limit", async () => {
  const arm = vi.fn();
  render(<ImportPredictionPack provider="kalshi" market="DEMO" canArm arm={arm}/>);
  const pack = {
    schema_version:2, asset_class:"event_contract", id:"demo", leg_policy:"best_edge",
    market:{provider:"kalshi",market_id:"DEMO"},minimum_edge:"0.01",
    forecast:{source:"manual",input_version:"manual-v1",as_of_ms:1234567890000,expires_at_ms:1234567900000,probability_yes:"0.58"},
    risk:{max_loss:"1",per_order_contracts:"1",per_market_capital:"20",per_run_capital:"20",max_open_markets:1},
  };
  const text = JSON.stringify(pack).replace('"max_loss":"1"', '"max_loss":"1","max_\\u006coss":"20"');
  const file = Object.assign(new File([text], "event.json"), {text: async () => text});
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), {target:{files:[file]}});
  expect((await screen.findByRole("alert")).textContent).toMatch(/invalid JSON/i);
  expect(screen.queryByText("Start paper run from pack")).toBeNull();
  expect(arm).not.toHaveBeenCalled();
});
