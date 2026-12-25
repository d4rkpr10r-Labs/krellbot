/** Missing and unfamiliar declarations never imply executable size. */
export function FillModel({ value }: { value: unknown }) {
  const model = value as Record<string, unknown> | null | undefined;
  const { id, version, timeframe, resolution, assumptions, size } = model ?? {};
  const label =
    id === "bar_close"
      ? "Bar close"
      : id === "next_open"
        ? "Next open"
        : id === "depth_constrained"
          ? "Depth constrained"
          : null;
  const known =
    label &&
    version === 1 &&
    size === "unknown" &&
    resolution === (id === "depth_constrained" ? "order_book" : "bar") &&
    typeof timeframe === "string" &&
    ["1h", "4h", "1d", "unknown"].includes(timeframe) &&
    typeof assumptions === "string" &&
    assumptions.length > 0;
  return (
    <span data-testid="spot-fill-model">
      {known ? (
        <>
          <strong>{label} v1</strong> · {timeframe} {resolution === "bar" ? "bars" : "order book"} ·{" "}
        </>
      ) : (
        "Fill model unknown · "
      )}
      Executable size unknown. {known ? assumptions : null}
    </span>
  );
}

/** Summarize repeated trial assumptions without hiding a different resolution or missing evidence. */
export function ScoredModels({ values }: { values?: unknown[] }) {
  const models = new Map<string, unknown>();
  for (const value of values?.length ? values : [null]) models.set(JSON.stringify(value), value);
  return (
    <>
      {[...models.values()].map((model, index) => (
        <p className="kbot-research__panel-note" key={index}>
          <FillModel value={model} />
        </p>
      ))}
    </>
  );
}
