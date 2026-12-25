import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import { ReplayHashes, type ReplayEvidence } from "./ReplayEvidence";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("keeps duplicate JSON properties visible to the strict API when checking an imported digest", async () => {
  const posts: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, options) => {
    posts.push(options.body);
    return Response.json({error:{message:"Ambiguous recording"}}, {status:400});
  }));
  render(<PredictionReplay provider="polymarket" market_id="12" />);
  fireEvent.click(screen.getByText("Record and replay observations"));
  const raw = '{"format":"krellbot.prediction-recording.v1","provider":"kalshi","provider":"polymarket","market_id":"12","source":"Fixture","observations":[{"captured_at_ms":1000},{"captured_at_ms":2000}]}';
  const file = {size: raw.length, text: async () => raw};
  fireEvent.change(screen.getByLabelText("Import recording"), {target: {files:[file]}});
  fireEvent.change(await screen.findByLabelText("Expected recording SHA-256 (optional)"), {target: {value:"a".repeat(64)}});
  for (const [label, value] of [["YES probability","0.9"], ["Forecast source","Demo"],
    ["Forecast observed","1970-01-01T00:00:00"], ["Forecast expires","1970-01-01T00:10:00"]]) {
    fireEvent.change(screen.getByLabelText(label), {target:{value}});
  }
  fireEvent.click(screen.getByRole("button", {name:"Replay recording"}));
  expect(await screen.findByText("Ambiguous recording")).toBeDefined();
  expect(posts[0]).toContain(raw);
  expect(JSON.parse(posts[0]).recording_sha256).toBe("a".repeat(64));
});

it("never offers an incomplete manifest as an exact result", () => {
  const partial = {format:"krellbot.prediction-evidence.v1", kind:"exact"} as ReplayEvidence;
  render(<ReplayHashes evidence={partial} />);
  expect(screen.queryByText("Exact saved pack")).toBeNull();
  expect(screen.queryByText("Export replay evidence")).toBeNull();
  expect(screen.getByText(/evidence unavailable/)).toBeDefined();
});
