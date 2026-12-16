/** Reject duplicate fields before a UI import can collapse two different instructions.
 * In valid JSON every colon outside a string names exactly one object member.
 * A repeated key, even with different escapes, removes at least one member
 * from the parsed tree. Array indices never count as named fields.
 */
export class AmbiguousPackField extends SyntaxError {}

export function parsePackJson(text: string): unknown {
  let members = 0;
  const document: unknown = JSON.parse(text, (_key, value: unknown) => {
    if (typeof value === "number" && !Number.isFinite(value)) throw new AmbiguousPackField("Invalid number");
    if (value && typeof value === "object" && !Array.isArray(value)) members += Object.keys(value).length;
    return value;
  });
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted && char === "\\") i++;
    else if (char === '"') quoted = !quoted;
    else if (!quoted && char === ":") members--;
  }
  if (members !== 0) throw new AmbiguousPackField("Repeated field");
  return document;
}
