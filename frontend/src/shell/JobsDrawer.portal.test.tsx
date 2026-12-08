/**
 * The Jobs drawer opens full height (M41.3). The brand bar's
 * backdrop-filter makes it the containing block for fixed children, so the
 * drawer is portaled to <body>, outside the header, inside its own scoped
 * Signal root. Close and Escape still return focus to the Jobs button.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { JobsDrawer, type JobsClient } from "./JobsDrawer";

afterEach(cleanup);

const client: JobsClient = {
  list: () => Promise.resolve([{ id: "job-1", kind: "research.backtest", state: "running" }]),
};

function renderInHeader(): HTMLElement {
  render(
    <header data-testid="brandbar" style={{ backdropFilter: "blur(10px)" }}>
      <JobsDrawer client={client} />
    </header>,
  );
  return screen.getByRole("button", { name: "Jobs" });
}

async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
  });
}

describe("the Jobs drawer is portaled out of the header", () => {
  it("mounts the dialog under <body>, outside the header, in its scoped root", async () => {
    const trigger = renderInHeader();
    fireEvent.click(trigger);
    await settle();
    const dialog = screen.getByRole("dialog", { name: "Jobs" });
    expect(screen.getByTestId("brandbar").contains(dialog)).toBe(false);
    const root = dialog.closest(".kbot-jobs__portal");
    expect(root).not.toBeNull();
    expect(root?.classList.contains("kbot-shell__jobs-root")).toBe(true);
    expect(root?.parentElement).toBe(document.body);
    expect(screen.getByTestId("job-row").textContent).toContain("job-1");
  });

  it("Close removes the portal and returns focus to the Jobs button", async () => {
    const trigger = renderInHeader();
    fireEvent.click(trigger);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Close jobs drawer" }));
    expect(screen.queryByRole("dialog", { name: "Jobs" })).toBeNull();
    expect(document.querySelector(".kbot-jobs__portal")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("Escape inside the portaled dialog closes it and returns focus", async () => {
    const trigger = renderInHeader();
    fireEvent.click(trigger);
    await settle();
    const refresh = screen.getByTestId("jobs-refresh");
    refresh.focus();
    fireEvent.keyDown(refresh, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Jobs" })).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });
});
