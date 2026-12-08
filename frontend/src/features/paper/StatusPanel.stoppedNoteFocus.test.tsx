/**
 * After the panel's own Stop, the stopped note takes keyboard focus only if
 * the Stop interaction still holds it when the answer arrives. If the person
 * has moved on meanwhile (opened the header's More menu, or moved focus to
 * another control), the note still says what stopped, in its live region,
 * and their focus and the menu are left as they are.
 *
 * Stop is answered in two steps: the stop itself, then the reads that word
 * the note (the next status and what the run left in place). Each is held
 * here in turn; a browser click focuses the button it presses, so each
 * press below focuses its button first. Focus that moved on and then fell
 * back to the page still counts as moved; focus that only left the Stop
 * button (disabled, or gone with its run) does not.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Navigation } from "../../shell/Navigation";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ETH: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "coinbase",
  pair: "ETH-USD",
  mode: "paper",
  pack_id: "pack-ETH-USD",
};
const NONE: PaperStatus = { schema_version: "1", armed: false };
const NOTE = "Stopped pack-ETH-USD on coinbase ETH-USD.";

type Held = "stop" | "reads";

/** One running ETH run. ``held`` names the answer kept back until ``release``. */
function heldClient(held: Held) {
  let running = true;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const disarm = vi.fn(async () => {
    if (held === "stop") await gate;
    running = false;
    return {
      schema_version: "1",
      code: "disarmed",
      ok: true,
      message: "disarmed",
      effect: "changed",
      revision_before: "a",
      revision_after: "b",
    };
  });
  // Read only after a confirmed stop, beside the next status: holding it
  // holds the note.
  const getLeftInPlace = vi.fn(async () => {
    if (held === "reads") await gate;
    return [];
  });
  const client = {
    getStatus: vi.fn(async () => (running ? ETH : NONE)),
    disarm,
    getLeftInPlace,
  } as unknown as PaperClient;
  // The held call has been made: the stop is out, its answer is not in.
  const waitUntilHeld = () =>
    vi.waitFor(() => expect((held === "stop" ? disarm : getLeftInPlace).mock.calls.length).toBe(1));
  return { client, release: () => act(async () => release()), waitUntilHeld };
}

function renderShellWithPanel(client: PaperClient): void {
  render(
    <>
      <Navigation active="workstation" onChange={() => {}} />
      <StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />
    </>,
  );
}

/** Focus, then click: what a browser does when the button is pressed. */
function press(button: HTMLElement): void {
  button.focus();
  fireEvent.click(button);
}

function moreToggle(): HTMLElement {
  return screen.getByTestId("kbot-nav-more-toggle");
}

function moreOpen(): boolean {
  return (
    screen.getByTestId("kbot-nav-more").getAttribute("data-open") === "1" &&
    moreToggle().getAttribute("aria-expanded") === "true"
  );
}

async function pressStop(): Promise<void> {
  press(await screen.findByRole("button", { name: /^stop paper run$/i }));
}

/** The note is shown, says what stopped, and is the panel's live status. */
async function stoppedNote(): Promise<HTMLElement> {
  const note = await screen.findByTestId("paper-status-stopped-note");
  expect(note.textContent).toBe(NOTE);
  expect(note.getAttribute("role")).toBe("status");
  return note;
}

describe.each<Held>(["stop", "reads"])("Stop's answer held at %s", (held) => {
  it("leaves More open and focus on its toggle when More was opened while Stop was answered", async () => {
    const { client, release, waitUntilHeld } = heldClient(held);
    renderShellWithPanel(client);
    await pressStop();
    await waitUntilHeld();

    press(moreToggle());
    expect(moreOpen()).toBe(true);
    await release();

    const note = await stoppedNote();
    expect(moreOpen()).toBe(true);
    expect(document.activeElement).toBe(moreToggle());
    expect(document.activeElement).not.toBe(note);
  });

  it("leaves focus in the More menu when it was opened from the keyboard", async () => {
    const { client, release, waitUntilHeld } = heldClient(held);
    renderShellWithPanel(client);
    await pressStop();
    await waitUntilHeld();

    press(moreToggle());
    const research = within(screen.getByTestId("kbot-nav-more")).getByRole("button", { name: "Research" });
    research.focus();
    expect(moreOpen()).toBe(true);
    await release();

    await stoppedNote();
    expect(moreOpen()).toBe(true);
    expect(document.activeElement).toBe(research);
  });

  it("leaves focus on another control it was moved to", async () => {
    const { client, release, waitUntilHeld } = heldClient(held);
    renderShellWithPanel(client);
    await pressStop();
    await waitUntilHeld();

    const settings = within(screen.getByTestId("kbot-nav")).getByRole("button", { name: "Settings" });
    settings.focus();
    await release();

    await stoppedNote();
    expect(document.activeElement).toBe(settings);
  });

  it("leaves focus alone when it moved to another control and then left it for nothing focusable", async () => {
    const { client, release, waitUntilHeld } = heldClient(held);
    renderShellWithPanel(client);
    await pressStop();
    await waitUntilHeld();

    const settings = within(screen.getByTestId("kbot-nav")).getByRole("button", { name: "Settings" });
    settings.focus();
    // A click on text, not a control: focus falls back to the page itself.
    settings.blur();
    expect(document.activeElement).toBe(document.body);
    await release();

    const note = await stoppedNote();
    expect(document.activeElement).toBe(document.body);
    expect(document.activeElement).not.toBe(note);
  });

  it("moves focus to the note when nothing moved it after Stop", async () => {
    const { client, release, waitUntilHeld } = heldClient(held);
    renderShellWithPanel(client);
    const stop = await screen.findByRole("button", { name: /^stop paper run$/i });
    press(stop);
    await waitUntilHeld();

    // Nothing else took focus. While the stop itself is answered, the Stop
    // button keeps it, disabled; once the stop is confirmed the button has
    // gone with its run, and focus is on the page itself.
    expect(document.activeElement).toBe(held === "stop" ? stop : document.body);
    await release();

    const note = await stoppedNote();
    expect(document.activeElement).toBe(note);
    expect(moreOpen()).toBe(false);
  });
});
