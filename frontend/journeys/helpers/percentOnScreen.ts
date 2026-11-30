/**
 * A Research percentage as the workstation shows it (M39.41): the exact
 * value, as the receipt's JSON number spells it, rounded half to even to two
 * places on its digits (never a float), without "-0.00". Independent of the
 * app's own formatter, so a journey can tie the screen to the receipt.
 */
export function percentOnScreen(exact: number | string): string {
  const text = String(exact).trim();
  const m = /^([-+]?)(\d*)(?:\.(\d*))?(?:[eE]([-+]?\d+))?$/.exec(text);
  if (!m || `${m[2]}${m[3] ?? ""}` === "") throw new Error(`not a decimal: ${JSON.stringify(exact)}`);
  const digits = m[2] + (m[3] ?? "");
  let units = BigInt(digits || "0");
  let scale = (m[3] ?? "").length - Number(m[4] ?? "0");
  if (scale < 0) {
    units *= 10n ** BigInt(-scale);
    scale = 0;
  }
  let hundredths: bigint;
  if (scale <= 2) {
    hundredths = units * 10n ** BigInt(2 - scale);
  } else {
    const divisor = 10n ** BigInt(scale - 2);
    hundredths = units / divisor;
    const twice = (units % divisor) * 2n;
    if (twice > divisor || (twice === divisor && hundredths % 2n === 1n)) hundredths += 1n;
  }
  const out = hundredths.toString().padStart(3, "0");
  return `${m[1] === "-" && hundredths !== 0n ? "-" : ""}${out.slice(0, -2)}.${out.slice(-2)}`;
}
