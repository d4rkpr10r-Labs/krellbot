import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { KrellMode } from "../krell/client";
import { readRunMode, writeRunMode } from "./runModePersistence";
import { useRunMode } from "./useRunMode";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function profileReader(mode: KrellMode | null) {
  return vi.fn(async () => mode);
}

describe("useRunMode", () => {
  it("is pending until Krell's profile is read, then Guided for a new person", async () => {
    let finish: (mode: KrellMode | null) => void = () => undefined;
    const read = vi.fn(
      () =>
        new Promise<KrellMode | null>((resolve) => {
          finish = resolve;
        }),
    );
    const { result } = renderHook(() => useRunMode({ reading: true, readProfileMode: read }));
    expect(result.current.mode).toBeNull();
    await act(async () => {
      finish(null);
    });
    expect(result.current.mode).toBe("guided");
    expect(read).toHaveBeenCalledTimes(1);
    expect(readRunMode()).toBeNull();
  });

  it("opens Advanced for the advanced profile without storing it", async () => {
    const { result } = renderHook(() =>
      useRunMode({ reading: true, readProfileMode: profileReader("advanced") }),
    );
    await waitFor(() => {
      expect(result.current.mode).toBe("advanced");
    });
    expect(readRunMode()).toBeNull();
  });

  it("uses Guided when the profile cannot be read", async () => {
    const read = vi.fn(async () => {
      throw new Error("engine unreachable");
    });
    const { result } = renderHook(() => useRunMode({ reading: true, readProfileMode: read }));
    await waitFor(() => {
      expect(result.current.mode).toBe("guided");
    });
  });

  it("uses Guided when the profile read takes too long", async () => {
    vi.useFakeTimers();
    const read = vi.fn(() => new Promise<KrellMode | null>(() => undefined));
    const { result } = renderHook(() => useRunMode({ reading: true, readProfileMode: read }));
    expect(result.current.mode).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(result.current.mode).toBe("guided");
  });

  it("does not read the profile while Run is not shown", () => {
    const read = profileReader("advanced");
    const { result } = renderHook(() => useRunMode({ reading: false, readProfileMode: read }));
    expect(read).not.toHaveBeenCalled();
    expect(result.current.mode).toBeNull();
  });

  it("a stored choice wins over the profile and is used without reading it", () => {
    writeRunMode("guided");
    const read = profileReader("advanced");
    const { result } = renderHook(() => useRunMode({ reading: true, readProfileMode: read }));
    expect(result.current.mode).toBe("guided");
    expect(read).not.toHaveBeenCalled();
  });

  it("remembers the person's choice", async () => {
    const { result, unmount } = renderHook(() =>
      useRunMode({ reading: true, readProfileMode: profileReader(null) }),
    );
    await waitFor(() => {
      expect(result.current.mode).toBe("guided");
    });
    act(() => {
      result.current.choose("advanced");
    });
    expect(result.current.mode).toBe("advanced");
    expect(readRunMode()).toBe("advanced");
    unmount();
    const again = renderHook(() =>
      useRunMode({ reading: true, readProfileMode: profileReader(null) }),
    );
    expect(again.result.current.mode).toBe("advanced");
  });

  it("reads the profile again on the next visit to Run", async () => {
    const read = vi
      .fn<() => Promise<KrellMode | null>>()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce("advanced");
    const { result, rerender } = renderHook(
      ({ reading }) => useRunMode({ reading, readProfileMode: read }),
      { initialProps: { reading: true } },
    );
    await waitFor(() => {
      expect(result.current.mode).toBe("guided");
    });
    rerender({ reading: false });
    rerender({ reading: true });
    await waitFor(() => {
      expect(result.current.mode).toBe("advanced");
    });
    expect(read).toHaveBeenCalledTimes(2);
  });
});
