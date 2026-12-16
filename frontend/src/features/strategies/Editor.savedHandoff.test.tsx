import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor, type StrategyClient } from "./Editor";

afterEach(cleanup);

it("keeps later edits out of the saved strategy handed to Research", async () => {
  const saved = { id: "sample", label: "Saved" };
  const initial = { revision_id: "rev-1", state: "draft" as const, bytes: JSON.stringify(saved) };
  const validated = { revision_id: initial.revision_id, state: "validated", pack: saved, errors: [] };
  const client: StrategyClient = {
    create: vi.fn(),
    edit: vi.fn(),
    validate: vi.fn().mockResolvedValue(validated),
    arm: vi.fn(),
  };
  const onRevision = vi.fn();
  const onOpenResearch = vi.fn();
  render(
    <Editor
      client={client}
      initial={initial}
      onRevision={onRevision}
      onOpenResearch={onOpenResearch}
    />,
  );

  const primary = () => document.querySelectorAll(".kbot-strategy-editor__action--primary");
  const validate = screen.getByRole("button", { name: "Validate" });
  expect(Array.from(primary())).toEqual([validate]);
  expect(screen.queryByRole("button", { name: "Backtest in Research" })).toBeNull();

  const label = screen.getByLabelText("Label") as HTMLInputElement;
  fireEvent.change(label, { target: { value: "Unsaved" } });
  expect(screen.getByText(/Unsaved changes/)).toBeDefined();
  expect(Array.from(primary())).toEqual([screen.getByRole("button", { name: "Save" })]);
  fireEvent.click(validate);
  const research = await screen.findByRole("button", { name: "Backtest in Research" });
  expect(client.validate).toHaveBeenCalledWith(initial.revision_id);
  expect(onRevision).toHaveBeenCalledWith(validated, initial.bytes);
  expect(label.value).toBe("Unsaved");
  expect(onOpenResearch).not.toHaveBeenCalled();
  fireEvent.click(research);
  expect(onOpenResearch).toHaveBeenCalledTimes(1);
  expect(client.arm).not.toHaveBeenCalled();
  expect(client.edit).not.toHaveBeenCalled();
  expect(client.create).not.toHaveBeenCalled();
});
