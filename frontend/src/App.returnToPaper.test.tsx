import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";

const { fleet, session, arm } = vi.hoisted(() => ({
  fleet: vi.fn(), session: vi.fn(), arm: vi.fn(),
}));
vi.mock("./loopbackSession", () => ({ ensureLoopbackSession: session }));
vi.mock("./features/paper/client", () => ({
  createHttpClient: () => ({ listFleet: fleet, arm }),
}));
vi.mock("./release/ReleasePolicyProvider", async (original) => ({
  ...await original<typeof import("./release/ReleasePolicyProvider")>(),
  ReleasePolicyProvider: ({ children }: React.PropsWithChildren) => children,
}));
vi.mock("./shell/WorkstationShell", () => ({
  WorkstationShell: () => <div>Workspace opened</div>,
}));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
  vi.resetAllMocks();
});

const label = "Open saved paper runs";
const saved = { armed: true, deployments: [{ mode: "paper", entries_paused: true }] };

it("offers a return after session recovery without starting another strategy", async () => {
  let ready!: (value: boolean) => void;
  session.mockReturnValue(new Promise<boolean>((resolve) => { ready = resolve; }));
  fleet.mockResolvedValue(saved);
  render(<App />);
  expect(fleet).not.toHaveBeenCalled();
  await act(async () => ready(true));
  const button = screen.getByRole("button", { name: label });
  expect(screen.queryByText("Workspace opened")).toBeNull();
  fireEvent.click(button);
  expect(screen.getByText("Workspace opened")).toBeTruthy();
  expect(new URL(window.location.href).searchParams.get("view")).toBe("workstation");
  expect(arm).not.toHaveBeenCalled();
});

it.each(["no session", "read error", "empty", "live only", "inconsistent"])(
  "keeps Welcome without a paper shortcut for %s", async (reason) => {
    session.mockResolvedValue(reason !== "no session");
    if (reason === "read error") fleet.mockRejectedValue(new Error("offline"));
    else fleet.mockResolvedValue({
      armed: reason !== "inconsistent",
      deployments: reason === "empty" ? [] : [{ mode: reason === "live only" ? "live" : "paper" }],
    });
    await act(async () => { render(<App />); });
    expect(fleet).toHaveBeenCalledTimes(reason === "no session" ? 0 : 1);
    expect(screen.queryByText(label)).toBeNull();
    expect(screen.getByTestId("first-run-wizard-primary")).toBeTruthy();
    expect(arm).not.toHaveBeenCalled();
  },
);

it("ignores a late fleet response once the person has chosen setup", async () => {
  session.mockResolvedValue(true);
  let finish!: (value: typeof saved) => void;
  fleet.mockReturnValue(new Promise<typeof saved>((resolve) => { finish = resolve; }));
  await act(async () => { render(<App />); });
  expect(fleet).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
  await act(async () => finish(saved));
  expect(screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step")).toBe("choose");
  expect(screen.queryByText(label)).toBeNull();
  expect(arm).not.toHaveBeenCalled();
});

it("ignores a read from an earlier visit to Welcome", async () => {
  session.mockResolvedValue(true);
  let finishFirst!: (value: typeof saved) => void;
  fleet.mockReturnValueOnce(new Promise<typeof saved>((resolve) => { finishFirst = resolve; }));
  fleet.mockResolvedValueOnce({ armed: false, deployments: [] });
  await act(async () => { render(<App />); });
  fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Back to welcome" })); });
  expect(fleet).toHaveBeenCalledTimes(2);
  await act(async () => finishFirst(saved));
  expect(screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step")).toBe("welcome");
  expect(screen.queryByText(label)).toBeNull();
});
