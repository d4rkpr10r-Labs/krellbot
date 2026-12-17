import { webcrypto } from "node:crypto";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };

it.each([2, 3])("never routes prediction v%s through the spot workflow", version => {
  const pack = { schema_version:version, asset_class: version === 2 ? "event_contract" : "joint", id:"event" };
  const open = vi.fn();
  render(<Editor client={client} initial={{revision_id:"saved",state:"validated",bytes:JSON.stringify(pack)}}
    onOpenInRun={open} onOpenResearch={open}/>);
  const run = screen.getByTestId("editor-open-in-run") as HTMLButtonElement;
  expect(run.disabled).toBe(true);
  fireEvent.click(run);
  expect(open).not.toHaveBeenCalled();
  expect(screen.queryByText("Backtest in Research")).toBeNull();
  screen.getByText(version === 2 ? /event.*markets/i : /joint.*replay/i);
});

it.each([
  {schema_version:3, asset_class:"joint", private_notes:"demo"},
  {schema_version:1.1, origin:"/home/demo/private.csv"},
  {schema_version:1, label:"password=DEMO"},
  {schema_version:2,forecast:{source:"token=DEMO"}},
])("refuses a nonportable raw file", pack => {
  const download = vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:unsafe");
  vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(()=>{});
  render(<Editor client={client} />);
  fireEvent.change(screen.getByLabelText(/raw json/i), {target:{value:JSON.stringify(pack)}});
  fireEvent.click(screen.getByRole("button",{name:/^export pack$/i}));
  expect(download).not.toHaveBeenCalled();
});

it("downloads only the checked, exact saved joint revision", async () => {
  const pack = {schema_version:3,asset_class:"joint",id:"demo"};
  vi.stubGlobal("crypto",webcrypto);
  const canonical = '{"asset_class":"joint","id":"demo","schema_version":3}';
  const response = vi.spyOn(globalThis,"fetch").mockResolvedValue(new Response(canonical));
  const download = vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:checked");
  vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(()=>{});
  const revision = "a7e257652dedf8a3957a76814d436c2c511c01e894a2de79c12338920585a2df";
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(pack)}}/>);
  fireEvent.click(screen.getByRole("button",{name:/^export pack$/i}));
  await vi.waitFor(()=>expect(download).toHaveBeenCalledTimes(1));
  expect(response.mock.calls.some(([url])=>String(url).endsWith("/"+revision+"/download"))).toBe(true);
  expect(await (download.mock.calls[0][0] as Blob).text()).toEqual(canonical);
});

it("refuses changed response bytes and never downloads unsaved plan edits", async () => {
  vi.stubGlobal("crypto",webcrypto);
  const pack = {schema_version:1.1, execution:{entries:[]}, id:"example"};
  const revision = "1".repeat(64);
  const response = vi.spyOn(globalThis,"fetch").mockResolvedValue(new Response(JSON.stringify(pack)));
  const download = vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:bad");
  vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(()=>{});
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(pack)}}/>);
  const button = screen.getByRole("button",{name:/^export pack$/i}) as HTMLButtonElement;
  fireEvent.click(button);
  await screen.findByText(/could not verify or download/i);
  expect(download).not.toHaveBeenCalled();
  response.mockClear();
  fireEvent.change(screen.getByLabelText(/raw json/i), {target:{value:JSON.stringify({...pack,id:"changed"})}});
  expect(button.disabled).toBe(true);
  fireEvent.click(button);
  expect(response).not.toHaveBeenCalled();
});

it("preserves validated scheduled eligibility when reopening from the library", () => {
  const pack = {schema_version:1.1, execution:{entries:[]}, id:"example"};
  const open = vi.fn();
  render(<Editor client={client}
    initial={{revision_id:"r",state:"validated",runnable:true,bytes:JSON.stringify(pack)}}
    onOpenInRun={open} />);
  fireEvent.click(screen.getByTestId("editor-open-in-run"));
  expect(open).toHaveBeenCalledWith("r");
});
