import { expect, it } from "vitest";
import { summarizeAlertCode } from "./alertCodeLabel";

it("keeps the skipped pack's relative path exact", () => {
  const path = "packs/community/bad_pack.JSON";
  expect(summarizeAlertCode(path, "pack_file_skipped").label).toBe(path);
});
