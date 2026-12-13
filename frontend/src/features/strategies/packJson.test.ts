import { expect, it } from "vitest";
import { parsePackJson } from "./packJson";

it.each([
  '{"loss":1,"loss":2}',
  '{"a":[{},{"max_loss":1,"max_\\u006coss":2}]}',
  '{"":{},"":{}}',
  '{"__proto__":"first","__proto__":"second"}',
  '{"threshold":1e800}',
  '{"a":{"d":3},"a":{"z":3}}',
])("refuses ambiguous or nonfinite document %s", text => {
  expect(() => parsePackJson(text)).toThrow(SyntaxError);
});

it("accepts escaped quotes, colons and the same key on separate levels or objects", () => {
  const example = { id:"one", text:'quote " colon : slash \\ and end \\', orders:[{id:"a"}, {id:"b"}] };
  expect(parsePackJson(JSON.stringify(example))).toEqual(example);
});
