import { useLayoutEffect } from "react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { useKrellHighlight } from "./useKrellHighlight";

afterEach(cleanup);

it("shows the highlight in the commit that reveals Krell's reply", () => {
  const seen: Array<string | null> = [];
  function Reply({ arrived }: { arrived: boolean }) {
    useKrellHighlight(arrived ? "highlight-target" : null);
    useLayoutEffect(() => {
      if (arrived) seen.push(document.querySelector("button")!.getAttribute("data-krell-highlight"));
    }, [arrived]);
    return <><button data-testid="highlight-target">Strategies</button>{arrived && <p>Strategies is up there.</p>}</>;
  }
  const { rerender } = render(<Reply arrived={false} />);
  rerender(<Reply arrived />);
  expect(seen).toEqual(["true"]);
});
