import { expect, it } from "vitest";
import { placeSetupTourCallout } from "./workspaceSetupTourPlacement";

it("reserves the measured sheet height without trying to float it in a gap too short for the card", () => {
  const result = placeSetupTourCallout({
    viewport: { width: 1440, height: 900 },
    target: { top: 420, left: 200, width: 1040, height: 36 },
    card: { width: 360, height: 210 },
    sheetHeight: 103,
    forbidden: [
      { top: 0, left: 0, width: 1440, height: 260 },
      { top: 460, left: 0, width: 1440, height: 440 },
    ],
  });
  expect(result.mode).toBe("sheet");
  expect(result.card).toEqual({ top: 797, left: 0, width: 1440, height: 103 });
});
