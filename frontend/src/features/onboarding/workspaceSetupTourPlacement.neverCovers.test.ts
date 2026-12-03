/**
 * The setup tour never covers what it points at (M41.2). With the view's h1
 * and every visible control passed as `forbidden`, the card never intersects
 * them or its target. It sits beside the target with a short leader line, in
 * the nearest free spot with no line, or docked as a bottom sheet with no line
 * at 640px and below and whenever no spot is free.
 */
import { describe, expect, it } from "vitest";
import {
  SETUP_TOUR_MAX_ARROW,
  placeSetupTourCallout,
  type Box,
} from "./workspaceSetupTourPlacement";

function intersects(a: Box, b: Box): boolean {
  return (
    a.left < b.left + b.width &&
    a.left + a.width > b.left &&
    a.top < b.top + b.height &&
    a.top + a.height > b.top
  );
}

const DESKTOP = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };
const CARD = { width: 360, height: 220 };

describe("a guarded placement never covers the h1, a control or the target", () => {
  it("rejects the side that would cover a control and keeps the leader line short", () => {
    const target = { top: 160, left: 48, width: 280, height: 64 };
    const h1 = { top: 96, left: 48, width: 520, height: 44 };
    // A button right of the target blocks the preferred right-hand side.
    const button = { top: 170, left: 360, width: 200, height: 44 };
    const placed = placeSetupTourCallout({
      viewport: DESKTOP,
      target,
      card: CARD,
      forbidden: [h1, button],
      sheetAtOrBelow: 640,
    });
    expect(placed.mode).toBe("beside");
    for (const box of [target, h1, button]) {
      expect(intersects(placed.card, box)).toBe(false);
    }
    const arrow = placed.arrow!;
    expect(Math.hypot(arrow.x2 - arrow.x1, arrow.y2 - arrow.y1)).toBeLessThanOrEqual(SETUP_TOUR_MAX_ARROW);
  });

  it("moves to the nearest free spot with no leader line when every side is taken", () => {
    const target = { top: 300, left: 600, width: 240, height: 60 };
    // Controls packed around the target on all four sides.
    const forbidden: Box[] = [
      { top: 40, left: 0, width: 1440, height: 250 },
      // Leaves a free band from 604px down to the bottom margin.
      { top: 370, left: 0, width: 1440, height: 230 },
      { top: 290, left: 0, width: 590, height: 80 },
      { top: 290, left: 850, width: 590, height: 80 },
    ];
    const placed = placeSetupTourCallout({
      viewport: DESKTOP,
      target,
      card: CARD,
      forbidden,
      sheetAtOrBelow: 640,
    });
    expect(placed.mode).toBe("free");
    expect(placed.arrow).toBeNull();
    expect(placed.spotlight).not.toBeNull();
    expect(intersects(placed.card, target)).toBe(false);
    for (const box of forbidden) {
      expect(intersects(placed.card, box)).toBe(false);
    }
  });

  it("drops the line when the only clear side is far from the target", () => {
    const target = { top: 120, left: 40, width: 1360, height: 560 };
    const placed = placeSetupTourCallout({
      viewport: DESKTOP,
      target,
      card: CARD,
      forbidden: [],
      sheetAtOrBelow: 640,
    });
    expect(intersects(placed.card, target)).toBe(false);
    if (placed.arrow) {
      const arrow = placed.arrow;
      expect(Math.hypot(arrow.x2 - arrow.x1, arrow.y2 - arrow.y1)).toBeLessThanOrEqual(SETUP_TOUR_MAX_ARROW);
    }
  });

  it("docks as a bottom sheet with no line on a desktop with no free spot", () => {
    const target = { top: 300, left: 600, width: 240, height: 60 };
    const everywhere = { top: 0, left: 0, width: 1440, height: 290 };
    const below = { top: 370, left: 0, width: 1440, height: 530 };
    const sides = [
      { top: 290, left: 0, width: 590, height: 80 },
      { top: 290, left: 850, width: 590, height: 80 },
    ];
    const placed = placeSetupTourCallout({
      viewport: DESKTOP,
      target,
      card: CARD,
      forbidden: [everywhere, below, ...sides],
      sheetAtOrBelow: 640,
    });
    expect(placed.mode).toBe("sheet");
    expect(placed.arrow).toBeNull();
    expect(placed.card.left).toBe(0);
    expect(placed.card.width).toBe(DESKTOP.width);
    expect(placed.card.top + placed.card.height).toBe(DESKTOP.height);
  });

  it("parks a card with no target away from a control at the bottom centre", () => {
    const bottomButton = { top: 700, left: 500, width: 440, height: 180 };
    const placed = placeSetupTourCallout({
      viewport: DESKTOP,
      target: null,
      card: CARD,
      forbidden: [bottomButton],
      sheetAtOrBelow: 640,
    });
    expect(placed.mode).toBe("free");
    expect(placed.arrow).toBeNull();
    expect(intersects(placed.card, bottomButton)).toBe(false);
  });
});

describe("at 640px and below the card docks as a bottom sheet", () => {
  it("spans the width, sits on the bottom edge and draws no line", () => {
    const target = { top: 210, left: 16, width: 340, height: 72 };
    const placed = placeSetupTourCallout({
      viewport: PHONE,
      target,
      card: { width: PHONE.width, height: 200 },
      forbidden: [],
      sheetAtOrBelow: 640,
    });
    expect(placed.mode).toBe("sheet");
    expect(placed.arrow).toBeNull();
    expect(placed.spotlight).not.toBeNull();
    expect(placed.card).toEqual({ top: PHONE.height - 200, left: 0, width: PHONE.width, height: 200 });
  });

  it("docks at exactly 640px and not at 641px", () => {
    const target = { top: 210, left: 16, width: 200, height: 60 };
    const at = placeSetupTourCallout({
      viewport: { width: 640, height: 844 },
      target,
      card: CARD,
      forbidden: [],
      sheetAtOrBelow: 640,
    });
    const above = placeSetupTourCallout({
      viewport: { width: 641, height: 844 },
      target,
      card: CARD,
      forbidden: [],
      sheetAtOrBelow: 640,
    });
    expect(at.mode).toBe("sheet");
    expect(above.mode).not.toBe("sheet");
  });
});
