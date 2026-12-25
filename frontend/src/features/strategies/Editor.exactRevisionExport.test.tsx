/**
 * Export pack downloads a saved revision the editor still shows unchanged as its exact stored bytes, from the
 * workstation's read route, and only after checking in the browser that their SHA-256 is the revision id. Bytes
 * that do not match, a refusal and no answer each say so and download nothing. While a download runs, Export pack
 * keeps its focus, says it is busy as Save does, and starts no second download. An answer that arrives after the
 * editor moved to another revision, strategy or workstation connection is dropped. Unsaved text still downloads as
 * typed.
 */
import { createHash } from "node:crypto";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

const pack = { ...seedOwnedStrategyPack("Exact export"), schema_version: 1 };
// The stored form differs from the editor's pretty text, so a match proves the bytes came from the workstation.
const stored = JSON.stringify(pack);
const revision = createHash("sha256").update(stored).digest("hex");
const ROUTE = `/api/v1/strategies/drafts/${revision}/download`;
const MISMATCH = "The bytes received do not match this saved revision, so nothing was downloaded. Try again.";
const NO_ANSWER =
  "The workstation did not answer, so nothing was downloaded. Check that it is running, then try again.";

let saved: Blob[];
let anchors: HTMLAnchorElement[];

beforeEach(() => {
  saved = [];
  anchors = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    saved.push(blob as Blob);
    return "blob:checked";
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    anchors.push(this);
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function answer(response: Promise<Response> | (() => Promise<Response>)) {
  const fetch = vi.fn((url: string) => {
    if (url !== ROUTE) {
      return Promise.reject(new Error("unexpected request " + url));
    }
    return typeof response === "function" ? response() : response;
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function client() {
  return { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
}

const initial = { revision_id: revision, state: "validated" as const, bytes: JSON.stringify(pack, null, 2) };

function openSaved(editorClient = client()) {
  return render(<Editor client={editorClient} initial={initial} />);
}

const exportButton = () => screen.getByRole("button", { name: /^export pack$/i }) as HTMLButtonElement;

it("downloads the saved revision's exact bytes once their SHA-256 matches the revision id", async () => {
  const fetch = answer(Promise.resolve(new Response(stored, { headers: { "Content-Type": "application/json" } })));
  openSaved();

  fireEvent.click(exportButton());

  await waitFor(() => expect(saved).toHaveLength(1));
  expect(await saved[0].text()).toBe(stored);
  expect(anchors.map((anchor) => anchor.download)).toEqual(["pack.json"]);
  expect(fetch).toHaveBeenCalledWith(ROUTE, { credentials: "same-origin", cache: "no-store", redirect: "error" });
  expect(screen.queryByRole("alert")).toBeNull();
});

it("downloads nothing when the bytes received are not the saved revision", async () => {
  answer(Promise.resolve(new Response(stored.replace("Exact export", "Edited export"))));
  openSaved();

  fireEvent.click(exportButton());

  expect((await screen.findByRole("alert")).textContent).toBe(MISMATCH);
  expect(saved).toEqual([]);
});

it("shows the workstation's refusal and downloads nothing", async () => {
  const message =
    "This saved revision holds a local path, credential or private note in its origin field, so it is not " +
    "downloaded. Remove the path, credential or note in the editor, save, then export again.";
  answer(Promise.resolve(Response.json({ ok: false, code: "revision_holds_private_text", message }, { status: 409 })));
  openSaved();

  fireEvent.click(exportButton());

  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(saved).toEqual([]);
});

it("says when the workstation does not answer and downloads nothing", async () => {
  answer(Promise.reject(new TypeError("Failed to fetch")));
  openSaved();

  fireEvent.click(exportButton());

  expect((await screen.findByRole("alert")).textContent).toBe(NO_ANSWER);
  expect(saved).toEqual([]);
});

it("keeps Export pack focused and announces it busy while one download runs, however often it is pressed", async () => {
  let release: (response: Response) => void = () => {};
  const fetch = answer(new Promise<Response>((resolve) => (release = resolve)));
  openSaved();
  exportButton().focus();

  fireEvent.click(exportButton());
  fireEvent.click(exportButton());

  expect(exportButton().disabled).toBe(false);
  expect(exportButton().getAttribute("aria-busy")).toBe("true");
  expect(document.activeElement).toBe(exportButton());
  expect(screen.getByTestId("editor-save-status").textContent).toBe("Exporting…");
  expect(fetch).toHaveBeenCalledTimes(1);
  await act(async () => release(new Response(stored)));
  await waitFor(() => expect(exportButton().getAttribute("aria-busy")).toBe("false"));
  expect(screen.getByTestId("editor-save-status").textContent).toBe("");
  expect(document.activeElement).toBe(exportButton());
  expect(saved).toHaveLength(1);
});

it("downloads unsaved edits as typed, without asking the workstation", async () => {
  const fetch = answer(Promise.resolve(new Response(stored)));
  openSaved();
  const typed = JSON.stringify({ ...pack, label: "Unsaved label" }, null, 2);
  fireEvent.change(screen.getByLabelText(/raw json/i), { target: { value: typed } });

  fireEvent.click(exportButton());

  expect(saved).toHaveLength(1);
  expect(await saved[0].text()).toBe(typed);
  expect(fetch).not.toHaveBeenCalled();
});

it("clears an earlier refusal when Export pack next downloads typed text", async () => {
  answer(Promise.resolve(new Response(stored.replace("Exact export", "Edited export"))));
  openSaved();
  fireEvent.click(exportButton());
  await screen.findByRole("alert");

  fireEvent.change(screen.getByLabelText(/raw json/i), { target: { value: JSON.stringify(pack) } });
  fireEvent.click(exportButton());

  expect(screen.queryByRole("alert")).toBeNull();
  expect(saved).toHaveLength(1);
});

it("drops a download that answers after the editor was replaced", async () => {
  let release: (response: Response) => void = () => {};
  answer(new Promise<Response>((resolve) => (release = resolve)));
  const view = openSaved();
  fireEvent.click(exportButton());

  view.unmount();
  await act(async () => release(new Response(stored)));

  expect(saved).toEqual([]);
});

it("drops a download that answers after a newer revision was saved", async () => {
  let release: (response: Response) => void = () => {};
  answer(new Promise<Response>((resolve) => (release = resolve)));
  const editorClient = client();
  const edited = { ...pack, label: "Newer revision" };
  editorClient.edit.mockResolvedValue({ revision_id: "f".repeat(64), state: "draft", pack: edited, errors: [] });
  openSaved(editorClient);
  fireEvent.click(exportButton());

  fireEvent.change(screen.getByLabelText(/raw json/i), { target: { value: JSON.stringify(edited, null, 2) } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.getByTestId("editor-revision-id").textContent).toContain("f".repeat(64)));
  await act(async () => release(new Response(stored)));

  expect(saved).toEqual([]);
  expect(screen.queryByRole("alert")).toBeNull();
});

it("drops a refusal that answers after the workstation connection changed", async () => {
  let release: (response: Response) => void = () => {};
  answer(new Promise<Response>((resolve) => (release = resolve)));
  const view = openSaved();
  fireEvent.click(exportButton());

  view.rerender(<Editor client={client()} initial={initial} />);
  await act(async () =>
    release(Response.json({ ok: false, code: "revision_changed", message: "Not this one." }, { status: 409 })),
  );

  expect(screen.queryByRole("alert")).toBeNull();
  expect(saved).toEqual([]);
});
