/**
 * Keep the first, last, minimum and maximum of every horizontal SVG unit.
 * Outputs are original offsets in time order. Always call on the original
 * visible slice so repeated zoom never samples a previously reduced line.
 */
export function envelopeIndices(length: number, width: number, valueAt: (i: number) => number): number[] {
  if (length <= width * 4) return Array.from({ length }, (_, index) => index);
  const indices: number[] = [];
  const column = (index: number) => Math.min(width - 1, Math.floor(index * width / (length - 1)));
  for (let first = 0; first < length; ) {
    const bucket = column(first);
    let low = first;
    let high = first;
    let end = first + 1;
    while (end < length && column(end) === bucket) {
      if (valueAt(end) < valueAt(low)) low = end;
      if (valueAt(end) > valueAt(high)) high = end;
      end++;
    }
    for (const index of [first, Math.min(low, high), Math.max(low, high), end - 1]) {
      if (indices.at(-1) !== index) indices.push(index);
    }
    first = end;
  }
  return indices;
}
