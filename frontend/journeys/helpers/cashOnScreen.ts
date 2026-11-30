/**
 * Free cash as the workstation shows it (M39.41): the wallet's exact decimal
 * rounded half to even to the cent, or "under 0.01" when it is not zero but
 * rounds to zero. Worked out on the digits, never a float, and independent
 * of the app's own formatter, so a journey can tie the screen to the wallet.
 */
export function cashOnScreen(exact: string): string {
  const m = /^([-+]?)(\d+)(?:\.(\d+))?$/.exec(exact.trim());
  if (!m) throw new Error(`not a plain decimal: ${JSON.stringify(exact)}`);
  const fraction = m[3] ?? "";
  const units = BigInt(m[2] + fraction);
  let cents: bigint;
  if (fraction.length <= 2) {
    cents = units * 10n ** BigInt(2 - fraction.length);
  } else {
    const divisor = 10n ** BigInt(fraction.length - 2);
    cents = units / divisor;
    const twice = (units % divisor) * 2n;
    if (twice > divisor || (twice === divisor && cents % 2n === 1n)) cents += 1n;
  }
  if (cents === 0n && units !== 0n) return "under 0.01";
  const digits = cents.toString().padStart(3, "0");
  return `${m[1] === "-" && cents !== 0n ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}
