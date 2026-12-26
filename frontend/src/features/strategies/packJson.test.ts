import { describe, expect, it } from "vitest";
import { parsePackJson, RepeatedField, repeatsAField } from "./packJson";

describe("strategy text that names one field twice", () => {
  it.each([
    ["the same name", '{"max_loss":"1","max_loss":"20"}'],
    ["an escaped spelling", '{"max_loss":"1","max_\\u006coss":"20"}'],
    ["an object inside a list", '{"orders":[{},{"price":"1","price":"2"}]}'],
    ["two objects under one name", '{"risk":{"max_loss":"1"},"risk":{"per_run_capital":"5"}}'],
    ["__proto__", '{"__proto__":"first","__proto__":"second"}'],
    ["an empty name", '{"":1,"":2}'],
    ["a number-like name", '{"1":"a","1":"b"}'],
    ["a name holding a colon and a quote", '{"a:\\"b":1,"a:\\u0022b":2}'],
  ])("is refused for %s", (_case, text) => {
    expect(() => parsePackJson(text)).toThrow(RepeatedField);
    expect(repeatsAField(text)).toBe(true);
  });
});

describe("text that names each field once reads as JSON.parse reads it", () => {
  it.each([
    ["names shared by separate objects and levels", '{"id":"a","orders":[{"id":"b"},{"id":"c"}],"risk":{"id":"d"}}'],
    ["__proto__ once", '{"__proto__":{"x":1},"y":2}'],
    ["number-like names that differ", '{"1":"a","01":"b","1.0":"c","-0":"d"}'],
    ["an empty name once", '{"":{"":[]}}'],
    ["colons, quotes and backslashes in strings", '{"note":"a: \\"b\\": c \\\\","path\\\\:":"x:y","end\\\\":"\\\\"}'],
    ["an escaped quote before a colon", '{"a":"\\":"}'],
    ["no object at all", '[1,"a:b",null,true]'],
    ["a number too large for a double", '{"threshold":1e800}'],
  ])("for %s", (_case, text) => {
    expect(parsePackJson(text)).toEqual(JSON.parse(text));
    expect(repeatsAField(text)).toBe(false);
  });

  it("keeps the same syntax errors", () => {
    for (const text of ["", "{", '{"a":1,}', "NaN", "\uFEFF{}"]) {
      expect(() => parsePackJson(text)).toThrow(SyntaxError);
      expect(repeatsAField(text)).toBe(false);
    }
  });

  it("reads nesting as deep as JSON.parse does", () => {
    const depth = 20000;
    const text = '{"a":'.repeat(depth) + "[".repeat(depth) + "]".repeat(depth) + "}".repeat(depth);
    expect(repeatsAField(text)).toBe(false);
    expect(repeatsAField(text.replace('{"a":', '{"b":0,"b":'))).toBe(true);
  });

  it("reads a large pack, and finds one repeat in it", () => {
    const orders = Array.from({ length: 20000 }, (_, i) => ({ id: `o${i}`, note: 'a "b": c \\', risk: { max_loss: "1" } }));
    const text = JSON.stringify({ id: "large", orders }, null, 2);
    expect(text.length).toBeGreaterThan(2_000_000);
    expect(repeatsAField(text)).toBe(false);
    expect(repeatsAField(text.replace('"id": "o19999"', '"id": "o19999", "id": "x"'))).toBe(true);
  });
});
