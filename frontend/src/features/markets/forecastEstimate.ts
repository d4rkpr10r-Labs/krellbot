/**
 * An estimate from past outcomes, as the workstation works it out (src/krellbot/application/forecast_estimate.py).
 * The page checks the workstation's answer against this before anyone reviews it, so the screen never shows a value
 * the stated method does not give.
 */

/** The method's version. A registered estimate names it, with its counts, as its input version. */
export const METHOD = "past-outcomes-v1";
export const MAX_CASES = 1_000_000;
/** As long as an armed run's forecast source may be. */
export const MAX_SOURCE = 200;
const PLACES = 12;

/** (yes + 1) / (cases + 2), rounded half to even at 12 places, in whole numbers only. */
export function estimateProbability(yes: number, cases: number): string {
  const numerator = BigInt(yes + 1) * 10n ** BigInt(PLACES);
  const denominator = BigInt(cases + 2);
  let whole = numerator / denominator;
  const twice = 2n * (numerator % denominator);
  if (twice > denominator || (twice === denominator && whole % 2n === 1n)) whole += 1n;
  return "0." + whole.toString().padStart(PLACES, "0");
}

export const inputVersion = (yes: number, cases: number) => `${METHOD}/${yes}-of-${cases}`;

/** Counts the method accepts: whole numbers, 1 to 1,000,000 cases, and no more YES cases than that. */
export const validCounts = (yes: number, cases: number) =>
  Number.isSafeInteger(cases) && Number.isSafeInteger(yes) && cases >= 1 && cases <= MAX_CASES && yes >= 0 && yes <= cases;

/** The source as it is sent: each run of spaces, tabs or line breaks becomes one space, and the ends are trimmed. */
export const plainSource = (text: string) => text.replace(/\s+/g, " ").trim();

/** A source the workstation stores: 1 to 200 characters, none of them a control, format or unassigned character. */
export const validSource = (text: string) =>
  text.length > 0 && [...text].length <= MAX_SOURCE && !/[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}]/u.test(text);
