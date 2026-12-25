import {createHash, randomBytes} from "node:crypto";
import {expect, it, vi} from "vitest";
import {Sha256, blobSha256} from "./sha256";

const reference = (bytes:Uint8Array) => createHash("sha256").update(bytes).digest("hex");

it("matches the published digests", () => {
  const text = (value:string) => new Sha256().update(new TextEncoder().encode(value)).hex();
  expect(text("")).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  expect(text("abc")).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  expect(text("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"))
    .toBe("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
});

it("gives every length around a block boundary the same digest however its bytes are split", () => {
  for (let length = 0; length <= 200; length++) {
    const bytes = new Uint8Array(randomBytes(length));
    const hash = new Sha256();
    // Uneven pieces cross the 64-byte blocks at every offset.
    for (let at = 0, step = 1; at < length; at += step, step = step % 67 + 1) hash.update(bytes.subarray(at, at + step));
    expect(hash.hex()).toBe(reference(bytes));
  }
});

it("hashes a Blob larger than its one MiB reads, and stops once aborted", async () => {
  const bytes = new Uint8Array(randomBytes(3 * 1024 * 1024 + 7));
  const blob = new Blob([bytes]);
  expect(await blobSha256(blob, new AbortController().signal)).toBe(reference(bytes));
  const stopped = new AbortController();
  stopped.abort();
  await expect(blobSha256(blob, stopped.signal)).rejects.toThrow();
});

it("reads no further one MiB part of a Blob once aborted", async () => {
  const blob = new Blob([new Uint8Array(3 * 1024 * 1024)]);
  const stop = new AbortController();
  // The abort arrives while the first part is read.
  const slice = vi.spyOn(blob, "slice").mockImplementation((...args) => {
    stop.abort();
    return Blob.prototype.slice.apply(blob, args);
  });
  await expect(blobSha256(blob, stop.signal)).rejects.toThrow();
  expect(slice).toHaveBeenCalledTimes(1);
});
