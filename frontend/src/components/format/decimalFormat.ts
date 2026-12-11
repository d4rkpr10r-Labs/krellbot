/**
 * How a screen shows the engine's exact decimal strings (M39.41).
 *
 * The wire stays exact: the API sends every digit, and only the screen
 * rounds. Rounding works on the decimal digits, never on a float, and
 * rounds half to even like the engine's Decimal. A `title` may carry the
 * exact value (see `exactTitle`); exports and copies keep the wire text.
 *
 * - Money (cash, P&L, fees, notional): the quote's cents, with a comma
 *   between each three whole digits ("1,000.00 USD", M41.15). An amount
 *   that is not zero but rounds to zero reads "under 0.01 USD".
 * - Unit prices and base quantities: exactly as the wire gives them up to 8
 *   places; a longer value rounds to 8 places, trailing zeros trimmed, and
 *   one that is not zero but rounds to it reads "under 0.00000001".
 * - Computed percentages: two places.
 * - Chart axes: the precision the step between ticks needs.
 */

type Parsed = { negative: boolean; digits: bigint; scale: number };

const DECIMAL = /^([-+]?)(\d*)(?:\.(\d*))?(?:[eE]([-+]?\d+))?$/;
// Beyond this an exponent is not a screen value; refuse it rather than build a huge number.
const MAX_EXPONENT = 1000;

function parseDecimal(text: string): Parsed | null {
  const match = DECIMAL.exec(text.trim());
  if (match === null) {
    return null;
  }
  const whole = match[2];
  const fraction = match[3] ?? "";
  if (whole === "" && fraction === "") {
    return null;
  }
  const exponent = match[4] === undefined ? 0 : Number(match[4]);
  if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > MAX_EXPONENT) {
    return null;
  }
  let digits = BigInt(`${whole}${fraction}` || "0");
  let scale = fraction.length - exponent;
  if (scale < 0) {
    digits *= 10n ** BigInt(-scale);
    scale = 0;
  }
  return { negative: match[1] === "-", digits, scale };
}

/** The value in units of 10^-places, rounded half to even (magnitude only). */
function toUnits(value: Parsed, places: number): bigint {
  if (value.scale <= places) {
    return value.digits * 10n ** BigInt(places - value.scale);
  }
  const divisor = 10n ** BigInt(value.scale - places);
  let units = value.digits / divisor;
  const twice = (value.digits % divisor) * 2n;
  if (twice > divisor || (twice === divisor && units % 2n === 1n)) {
    units += 1n;
  }
  return units;
}

function render(units: bigint, places: number, negative: boolean): string {
  const text = units.toString().padStart(places + 1, "0");
  const sign = negative && units !== 0n ? "-" : "";
  if (places === 0) {
    return `${sign}${text}`;
  }
  return `${sign}${text.slice(0, -places)}.${text.slice(-places)}`;
}

/** Drop trailing fraction zeros, keeping at least `minPlaces` of them. */
function trimZeros(text: string, minPlaces: number): string {
  const dot = text.indexOf(".");
  if (dot < 0) {
    return text;
  }
  let end = text.length;
  while (end > dot + 1 + minPlaces && text[end - 1] === "0") {
    end -= 1;
  }
  return text.slice(0, end === dot + 1 ? dot : end);
}

/** "0.01" for 2 places, "1" for none: the smallest amount `places` can show. */
function oneUnit(places: number): string {
  return places === 0 ? "1" : `0.${"1".padStart(places, "0")}`;
}

const GROUPABLE = /^([-+]?)(\d+)((?:\.\d*)?)$/;

/**
 * A comma between each three whole digits of a plain decimal string:
 * "1234567.891" → "1,234,567.891". Only the text changes: no digit is added,
 * dropped or rounded, and taking the commas out gives the same string back.
 * Anything else ("under 0.01", exponent notation) is returned as it is.
 * For screens only, never for a value sent, stored or read back.
 */
export function groupThousands(amount: string): string {
  const match = GROUPABLE.exec(amount);
  if (match === null) {
    return amount;
  }
  const [, sign, whole, fraction] = match;
  // One pass over the digits: the first group takes what is left over from threes.
  const first = whole.length % 3 || 3;
  const groups = [whole.slice(0, first)];
  for (let start = first; start < whole.length; start += 3) {
    groups.push(whole.slice(start, start + 3));
  }
  return `${sign}${groups.join(",")}${fraction}`;
}

function withCode(amount: string, code: string): string {
  return code === "" ? amount : `${amount} ${code}`;
}

/**
 * Exactly `places` fraction digits, rounded half to even on the digits.
 * A result of zero never carries a minus. Null when `text` is not a decimal.
 */
export function roundHalfEven(text: string, places: number): string | null {
  const value = parseDecimal(text);
  return value === null ? null : render(toUnits(value, places), places, value.negative);
}

/**
 * An exact decimal string in cents, half to even: two places, no quote
 * after it, grouped like all money ("3,001.86"). Lifted from Portfolio
 * history (M39.32), which still uses it.
 */
export function formatQuoteCents(text: string): string | null {
  const cents = roundHalfEven(text, 2);
  return cents === null ? null : groupThousands(cents);
}

/** Most places a unit price or a base quantity shows. */
const UNIT_PLACES = 8;

const PLAIN_DECIMAL = /^[-+]?\d+(?:\.(\d+))?$/;

/**
 * A price or a quantity: a plain decimal with at most 8 places is shown
 * exactly as sent, neither padded nor trimmed ("1634.1", "0.00540"). A
 * longer one rounds half to even to 8 places, trailing zeros trimmed; if it
 * is not zero but rounds to zero it reads "under 0.00000001", never "0".
 */
function upToEightPlaces(text: string): string | null {
  const trimmed = text.trim();
  const plain = PLAIN_DECIMAL.exec(trimmed);
  if (plain !== null && (plain[1] ?? "").length <= UNIT_PLACES) {
    return trimmed;
  }
  const value = parseDecimal(trimmed);
  if (value === null) {
    return null;
  }
  if (value.scale <= UNIT_PLACES) {
    // Exponent notation within 8 places, spelled out at its own places.
    return render(value.digits, value.scale, value.negative);
  }
  const units = toUnits(value, UNIT_PLACES);
  if (units === 0n && value.digits !== 0n) {
    return `under ${oneUnit(UNIT_PLACES)}`;
  }
  return trimZeros(render(units, UNIT_PLACES, value.negative), 0);
}

/** True when a formatted amount is the "under …" text for a nonzero value that rounds to zero. */
export function isUnderText(shown: string): boolean {
  return shown.startsWith("under ");
}

const QUOTE_CENTS: Readonly<Record<string, number>> = {
  USD: 2,
  USDT: 2,
  USDC: 2,
  EUR: 2,
  GBP: 2,
  CAD: 2,
  AUD: 2,
  JPY: 0,
};

/** Places a quote's money has: 2 for fiat and stablecoins, 0 for JPY, null for a coin quote (BTC, ETH, …). */
export function quoteCents(quote: string): number | null {
  return Object.hasOwn(QUOTE_CENTS, quote) ? QUOTE_CENTS[quote] : null;
}

/** A coin quote keeps up to this many places, trailing zeros trimmed. */
const COIN_QUOTE_PLACES = 8;

/**
 * Money (cash, free cash, equity, P&L, fees, notional) in the quote's
 * cents, grouped, with the quote after the number: "882.64 USD",
 * "1,000.00 USD". A coin quote keeps up to 8 trimmed places; with no quote
 * known, two places. A true zero reads "0.00 USD"; a nonzero amount that
 * rounds to zero reads "under 0.01 USD".
 */
export function formatMoney(text: string, quote: string): string | null {
  const amount = formatMoneyNumber(text, quote);
  return amount === null ? null : withCode(amount, quote);
}

/** `formatMoney` without the quote after it, for a place that names the asset already. */
export function formatMoneyNumber(text: string, quote: string): string | null {
  const value = parseDecimal(text);
  if (value === null) {
    return null;
  }
  const cents = quote === "" ? 2 : quoteCents(quote);
  const places = cents ?? COIN_QUOTE_PLACES;
  const units = toUnits(value, places);
  if (units === 0n && value.digits !== 0n) {
    return `under ${oneUnit(places)}`;
  }
  const amount = render(units, places, value.negative);
  return groupThousands(cents === null ? trimZeros(amount, 0) : amount);
}

/**
 * A unit price: as sent up to 8 places ("0.0812", "1634.1"), else rounded
 * to 8 and trimmed ("0.000012345678" → "0.00001235").
 */
export function formatPrice(text: string, quote = ""): string | null {
  const price = upToEightPlaces(text);
  return price === null ? null : withCode(price, quote);
}

/** A base quantity: as sent up to 8 places ("0.00540"), else rounded to 8 and trimmed. */
export function formatQuantity(text: string, asset = ""): string | null {
  const qty = upToEightPlaces(text);
  return qty === null ? null : withCode(qty, asset);
}

/**
 * A computed percentage with exactly two places: "17.99%". A number is
 * read through its shortest decimal spelling, then rounded on the digits.
 */
export function formatPercent(value: number | string): string | null {
  if (typeof value === "number" && !Number.isFinite(value)) {
    return null;
  }
  const rounded = roundHalfEven(String(value), 2);
  return rounded === null ? null : `${rounded}%`;
}

/**
 * An approximate amount ("about 92.59", a limit worked out from a typed
 * percent): cents, half to even, without ".00" when the cents are zero,
 * grouped like all money ("about 2,500").
 */
export function formatWholeOrCents(text: string): string | null {
  const value = parseDecimal(text);
  if (value === null) {
    return null;
  }
  const units = toUnits(value, 2);
  if (units === 0n && value.digits !== 0n) {
    return `under ${oneUnit(2)}`;
  }
  const amount = render(units, 2, value.negative);
  return groupThousands(amount.endsWith(".00") ? amount.slice(0, -3) : amount);
}

/**
 * The exact wire value for a `title`, when the screen shows anything else;
 * undefined when the shown text already is the exact value.
 */
export function exactTitle(exact: string, code: string, shown: string | null): string | undefined {
  if (shown === null) {
    return undefined;
  }
  const full = withCode(exact, code);
  return shown === full ? undefined : full;
}

/** Most places an axis label shows. */
const MAX_TICK_PLACES = 8;

/**
 * Places an axis needs: the fewest that show the step between its ticks
 * to within 1%. Ticks are already numbers, so this works on floats.
 */
export function tickDecimals(ticks: readonly number[]): number {
  const sorted = [...new Set(ticks.filter(Number.isFinite))].sort((a, b) => a - b);
  let step = Number.POSITIVE_INFINITY;
  for (let i = 1; i < sorted.length; i += 1) {
    step = Math.min(step, sorted[i] - sorted[i - 1]);
  }
  if (!Number.isFinite(step) || step <= 0) {
    return 0;
  }
  for (let places = 0; places < MAX_TICK_PLACES; places += 1) {
    const scale = 10 ** places;
    if (Math.abs(Math.round(step * scale) / scale - step) <= step / 100) {
      return places;
    }
  }
  return MAX_TICK_PLACES;
}

/**
 * Places for a chart's axis: the step's precision, except that a flat
 * series (padded by one unit either side) keeps its value's own places, up
 * to 8, so its line is labelled at its real value.
 */
export function axisDecimals(series: readonly number[], ticks: readonly number[]): number {
  const finite = series.filter(Number.isFinite);
  if (finite.length > 0 && Math.min(...finite) === Math.max(...finite)) {
    const fraction = /\.(\d+)$/.exec(String(finite[0]));
    return Math.min(fraction === null ? 0 : fraction[1].length, MAX_TICK_PLACES);
  }
  return tickDecimals(ticks);
}

/** One axis label at `places`, never "-0". */
export function formatTick(value: number, places: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const text = value.toFixed(places);
  return /^-0(?:\.0+)?$/.test(text) ? text.slice(1) : text;
}
