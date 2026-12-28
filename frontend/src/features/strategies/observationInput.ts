/** Convert individual observations without rounding decimal text or inventing empty books. */
export const periods: Record<string,number> = {"1h":3600000,"4h":14400000,"1d":86400000};
export const columns = ["open","high","low","close","volume"] as const;
export type NextInput = {
  venue:string; pairs:string[]; timeframe:string; open_ms:number; rate_due:boolean|null;
};

export function validInput(value: unknown, model: string, close: number): value is NextInput {
  if (!value || typeof value !== "object") return false;
  const input = value as Partial<NextInput>;
  return typeof input.venue === "string" && /^[a-z0-9_-]{1,48}$/.test(input.venue) &&
    Array.isArray(input.pairs) && input.pairs.length > 0 &&
    input.pairs.length <= (model === "basket_next_open" ? 4 : 1) &&
    new Set(input.pairs).size === input.pairs.length &&
    input.pairs.every(p => typeof p === "string" && /^[A-Z0-9./_-]{1,48}$/.test(p)) &&
    (model === "isolated_mark" ? typeof input.rate_due === "boolean" : input.rate_due === null) &&
    typeof input.open_ms === "number" && Number.isSafeInteger(input.open_ms) && input.open_ms > 0 &&
    input.open_ms <= 8_640_000_000_000_000 && typeof input.timeframe === "string" && Object.hasOwn(periods,input.timeframe) && input.open_ms + periods[input.timeframe] === close;
}

export function fixed(raw:string, label:string, zero=false) {
  if (typeof raw !== "string" || !/^(0|[1-9]\d{0,11})(\.\d{1,12})?$/.test(raw)) {
    throw new Error("Enter a decimal with up to 12 places for " + label + ".");
  }
  const [whole,part=""]=raw.split(".");
  const n=BigInt(whole+part.padEnd(12,"0"));
  if (!zero && n===0n) throw new Error(label+" must be positive.");
  return n;
}

export function candle(values:string[], timestamp:number, name:string) {
  if (values.length !== 5) throw new Error("Enter all five candle fields for "+name+".");
  const [open,high,low,close] = columns.map((field,i) => fixed(values[i],name+" "+field,field==="volume"));
  if (open<low || close<low || high<open || high<close) throw new Error("Check the high and low for "+name+".");
  return {ts_ms:timestamp,open:values[0],high:values[1],low:values[2],close:values[3],volume:values[4]};
}

function levels(raw:string, side:"asks"|"bids") {
  if (raw?.trim()==="none") return [];
  const rows=(raw??"").trim().split("\n");
  if (rows.length>100) throw new Error("Use at most 100 levels per side.");
  let last: bigint|undefined;
  return rows.map(row=>{
    const fields=row.trim().split(/\s+/);
    if (fields.length!==2) throw new Error("Supply price and size for "+side+", or type none for an empty side.");
    const price=fixed(fields[0],side+" price");
    fixed(fields[1],side+" size");
    if (last!==undefined && (side==="asks"?price<=last:price>=last)) throw new Error("Sort "+side+" best first.");
    last=price;
    return fields;
  });
}

export function depth(bids:string, asks:string, timestamp:number) {
  const book={observed_at_ms:timestamp,bids:levels(bids,"bids"),asks:levels(asks,"asks")};
  if (book.bids.length && book.asks.length && fixed(book.bids[0][0],"bid")>=fixed(book.asks[0][0],"ask")) {
    throw new Error("Best bid must be below best ask.");
  }
  return book;
}

export function rate(raw:string, timestamp:number, borrow:boolean) {
  const magnitude=fixed(!borrow && raw?.startsWith("-")?raw.slice(1):raw,"rate",true);
  if (magnitude>=1000000000000n) throw new Error("Rate magnitude must be less than one.");
  return {ts_ms:timestamp,rate:raw};
}
