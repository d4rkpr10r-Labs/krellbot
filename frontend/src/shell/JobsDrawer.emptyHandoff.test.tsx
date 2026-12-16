import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JobsDrawer } from "./JobsDrawer";

afterEach(cleanup);

it("keeps focus in the empty drawer and offers a direct way to start research", async () => {
  const onOpenResearch = vi.fn();
  render(<JobsDrawer client={{ list: async () => [] }} onOpenResearch={onOpenResearch} />);
  const trigger = screen.getByRole("button", { name: "Jobs" });
  fireEvent.click(trigger);
  const start = await screen.findByRole("button", { name: "Open Research" });
  const close = screen.getByRole("button", { name: "Close jobs drawer" });
  expect(document.activeElement).toBe(close);
  fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(start);
  fireEvent.keyDown(start, { key: "Tab" });
  expect(document.activeElement).toBe(close);
  fireEvent.click(start);
  expect(onOpenResearch).toHaveBeenCalledOnce();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(trigger);
});
