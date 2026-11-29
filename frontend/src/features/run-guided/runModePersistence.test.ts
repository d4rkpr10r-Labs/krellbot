import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  RUN_MODE_STORAGE_KEY,
  defaultRunMode,
  readRunMode,
  writeRunMode,
} from "./runModePersistence";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("run mode persistence", () => {
  it("stores the choice under a versioned key", () => {
    expect(RUN_MODE_STORAGE_KEY).toMatch(/\.v1$/);
    expect(readRunMode()).toBeNull();
    writeRunMode("advanced");
    expect(readRunMode()).toBe("advanced");
    writeRunMode("guided");
    expect(readRunMode()).toBe("guided");
    expect(JSON.parse(window.localStorage.getItem(RUN_MODE_STORAGE_KEY) ?? "")).toEqual({
      mode: "guided",
    });
  });

  it("reads nothing from a value it does not recognise", () => {
    window.localStorage.setItem(RUN_MODE_STORAGE_KEY, "not json");
    expect(readRunMode()).toBeNull();
    window.localStorage.setItem(RUN_MODE_STORAGE_KEY, JSON.stringify({ mode: "expert" }));
    expect(readRunMode()).toBeNull();
    window.localStorage.setItem(RUN_MODE_STORAGE_KEY, JSON.stringify("advanced"));
    expect(readRunMode()).toBeNull();
  });

  it("treats storage that throws as no choice, and never throws on write", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    expect(readRunMode()).toBeNull();
    expect(() => writeRunMode("advanced")).not.toThrow();
  });
});

describe("the default when nothing is stored", () => {
  it("is Guided for a new person and the standard profile, Advanced for the advanced profile", () => {
    expect(defaultRunMode(null)).toBe("guided");
    expect(defaultRunMode("standard")).toBe("guided");
    expect(defaultRunMode("advanced")).toBe("advanced");
  });
});
