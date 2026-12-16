import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type JSX,
} from "react";
import type {
  CatalogueDocument,
  CataloguePack,
  CheckoutResult,
  PackInstallResult,
  PacksClient,
} from "./client";
import { PackLibraryHttpError } from "./client";
import { plainTime, type PlainTime, type TimeOptions } from "../../components/format/timeFormat";
import {
  isLaunchPackFamilySku,
  LAUNCH_PACK_FAMILY_HONESTY,
  LAUNCH_PACK_FAMILY_SKU,
} from "./launchPackFamily";
import { PACK_SOURCES, SIGNED_CATALOGUE_BADGE } from "./packSources";
import { SUBSCRIPTION_PRICE } from "./paidDisclosures";
import "./PackCatalogue.signal.css";

export type PackCatalogueProps = {
  client: PacksClient;
  /** Fired after a successful install so the library can refresh. */
  onInstalled?: (result: PackInstallResult) => void;
  /** Fired after paid checkout so entitlements / library can refresh. */
  onCheckoutPaid?: (result: CheckoutResult) => void;
};

/**
 * Buckets whose rows have a pack file on this computer. A catalogue install
 * that only recorded a pending marker has no file and must not say Installed.
 */
const BUCKETS_WITH_PACK_FILE = new Set(["installed", "configured", "deployed"]);

export function installFeedback(bucket: string | undefined, version: string): string {
  if (bucket !== undefined && BUCKETS_WITH_PACK_FILE.has(bucket)) {
    return `Installed · ${bucket} · ${version}`;
  }
  // Nothing will fetch the file later; say so instead of implying a download.
  return `Not installed · ${version} · pack file not downloaded. This build can't download catalogue packs.`;
}

/** What went wrong loading the catalogue, for the error's Details. */
type CatalogueFailure = { detail: string };

function catalogueFailure(err: unknown): CatalogueFailure {
  if (err instanceof PackLibraryHttpError) {
    return { detail: `Catalogue failed (HTTP ${err.status})` };
  }
  return { detail: "Catalogue failed (no HTTP response)" };
}

function checkoutFailureMessage(err: unknown): string {
  if (err instanceof PackLibraryHttpError) {
    return `Checkout failed (HTTP ${err.status})`;
  }
  return "Checkout failed";
}

/*
 * When the latest list can't be used (the store can't be reached, or what it
 * sent is refused), the engine serves the list Krellbot saved the last time
 * it verified one (`stale`). Packs says so above that list, in plain words,
 * with the time in the person's own zone. The note names no cause, so it is
 * true whatever happened. A list from the store has no note.
 */
const SAVED_LIST_LEAD =
  "The latest list of Krellbot packs is unavailable right now, so this is the list Krellbot saved";
const INSTALLED_PACKS_KEEP_WORKING = "Your installed packs keep working.";

/**
 * When the saved list was verified, if the engine sent a time that reads as a
 * date and is not later than now. A later one (a clock that was set ahead) is
 * not shown as a date: the note says "earlier" instead.
 */
function savedListTime(
  verifiedAt: string | null | undefined,
  options: TimeOptions = {},
): PlainTime | null {
  if (typeof verifiedAt !== "string") return null;
  const ms = Date.parse(verifiedAt);
  const now =
    typeof options.now === "number" && Number.isFinite(options.now) ? options.now : Date.now();
  if (!(ms <= now)) return null; // not a date, or later than now
  const time = plainTime(ms, options);
  return time.iso === null ? null : time;
}

/** The saved-list note as a person reads it. */
export function savedListSentence(
  verifiedAt: string | null | undefined,
  options: TimeOptions = {},
): string {
  const time = savedListTime(verifiedAt, options);
  const when = time === null ? "earlier" : `on ${time.text}`;
  return `${SAVED_LIST_LEAD} ${when}. ${INSTALLED_PACKS_KEEP_WORKING}`;
}

export function PackCatalogue({
  client,
  onInstalled,
  onCheckoutPaid,
}: PackCatalogueProps): JSX.Element {
  const [document, setDocument] = useState<CatalogueDocument | null>(null);
  const [error, setError] = useState<CatalogueFailure | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowFeedback, setRowFeedback] = useState<Record<string, string>>({});
  const requestSeq = useRef(0);
  const actionSeq = useRef(0);

  const load = useCallback((): void => {
    const seq = (requestSeq.current += 1);
    setRefreshing(true);
    setError(null);
    client
      .listCatalogue()
      .then((next) => {
        if (seq !== requestSeq.current) return;
        setDocument(next);
        setError(null);
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) return;
        setError(catalogueFailure(err));
      })
      .finally(() => {
        if (seq === requestSeq.current) {
          setRefreshing(false);
        }
      });
  }, [client]);

  useEffect(() => {
    load();
  }, [load]);

  const handleInstall = useCallback(
    (pack: CataloguePack): void => {
      const seq = (actionSeq.current += 1);
      setBusyId(pack.id);
      setRowFeedback((prev) => {
        const next = { ...prev };
        delete next[pack.id];
        return next;
      });
      client
        .install(pack.id)
        .then((result) => {
          if (seq !== actionSeq.current) return;
          if (result.ok) {
            const bucket = result.pack?.bucket;
            const version = result.pack?.version ?? pack.version ?? "—";
            setRowFeedback((prev) => ({
              ...prev,
              [pack.id]: installFeedback(bucket, version),
            }));
            onInstalled?.(result);
            return;
          }
          const detail =
            result.code === "activation_required"
              ? "Activation required for paid packs."
              : (result.message ?? "Install refused");
          setRowFeedback((prev) => ({
            ...prev,
            [pack.id]: detail,
          }));
        })
        .catch((err: unknown) => {
          if (seq !== actionSeq.current) return;
          setRowFeedback((prev) => ({
            ...prev,
            [pack.id]: catalogueFailure(err).detail,
          }));
        })
        .finally(() => {
          if (seq === actionSeq.current) {
            setBusyId(null);
          }
        });
    },
    [client, onInstalled],
  );

  const handleCheckout = useCallback(
    (pack: CataloguePack): void => {
      const seq = (actionSeq.current += 1);
      setBusyId(pack.id);
      setRowFeedback((prev) => {
        const next = { ...prev };
        delete next[pack.id];
        return next;
      });
      client
        .startCheckout(pack.id)
        .then((result) => {
          if (seq !== actionSeq.current) return;
          if (result.status === "paid") {
            setRowFeedback((prev) => ({
              ...prev,
              [pack.id]: "Entitled · entitlements refreshed",
            }));
            onCheckoutPaid?.(result);
            return;
          }
          const detail =
            result.status === "failed"
              ? "Checkout refused. Trading and export stay available."
              : result.status === "refused"
                ? result.message === "sku not paid"
                  ? "Checkout is only for paid Krellbot packs."
                  : "Checkout refused."
                : "Checkout unreachable. Trading and export stay available.";
          setRowFeedback((prev) => ({
            ...prev,
            [pack.id]: detail,
          }));
        })
        .catch((err: unknown) => {
          if (seq !== actionSeq.current) return;
          setRowFeedback((prev) => ({
            ...prev,
            [pack.id]: checkoutFailureMessage(err),
          }));
        })
        .finally(() => {
          if (seq === actionSeq.current) {
            setBusyId(null);
          }
        });
    },
    [client, onCheckoutPaid],
  );

  const packs = document?.packs ?? [];
  const hasLaunchFamily = packs.some((pack) => isLaunchPackFamilySku(pack.id));
  const hasPaidRow = packs.some((pack) => pack.tier === "paid");
  const isSavedList = document?.stale === true;
  const savedAt = isSavedList ? savedListTime(document.verified_at) : null;

  return (
    <section
      className="kbot-pack-catalogue"
      role="region"
      aria-label={SIGNED_CATALOGUE_BADGE}
      data-testid="pack-catalogue-panel"
      data-pack-source="signed_catalogue"
    >
      <header className="kbot-pack-catalogue__head">
        <h2 className="kbot-pack-catalogue__title">Browse Krellbot packs</h2>
        <button
          type="button"
          className="kbot-pack-catalogue__refresh"
          data-testid="pack-catalogue-refresh"
          disabled={refreshing}
          aria-disabled={refreshing}
          aria-busy={refreshing}
          onClick={load}
        >
          {refreshing ? "Refreshing…" : "Refresh catalogue"}
        </button>
      </header>
      <p
        className="kbot-pack-catalogue__source"
        data-testid="pack-catalogue-source-badge"
        title={PACK_SOURCES.signed_catalogue.exact}
      >
        {SIGNED_CATALOGUE_BADGE}
      </p>
      <p
        className="kbot-pack-catalogue__helper"
        data-testid="pack-catalogue-subscription"
      >
        Free packs cost nothing. Paid packs come with the Krellbot packs
        subscription: {SUBSCRIPTION_PRICE}.
      </p>
      {hasPaidRow ? (
        // A row's Checkout starts a checkout for that one SKU and never
        // writes the license (application/checkout.py, start_checkout), and
        // rows look the same with or without a license. A paid catalogue
        // pack opens new positions only while the license allows, however it
        // was bought (catalog.requires_license_for, entitlements.EntryGate).
        <p
          className="kbot-pack-catalogue__helper"
          data-testid="pack-catalogue-checkout-note"
        >
          Checkout on a paid row is not the subscription. It is a separate
          checkout for that one pack, and it shows on every paid row,
          subscribers included. A pack bought this way still needs the
          subscription to open new positions.
        </p>
      ) : null}
      {hasLaunchFamily ? (
        <p
          className="kbot-pack-catalogue__helper"
          data-testid="pack-catalogue-launch-family-honesty"
        >
          {LAUNCH_PACK_FAMILY_HONESTY}
        </p>
      ) : null}
      {document !== null ? (
        <p className="kbot-pack-catalogue__meta" data-testid="pack-catalogue-version">
          catalogue {document.catalogue_version}
          {document.updated ? ` · updated ${document.updated}` : ""}
        </p>
      ) : null}
      {isSavedList ? (
        <p
          className="kbot-pack-catalogue__status"
          role="status"
          data-testid="pack-catalogue-saved-list-note"
        >
          {`${SAVED_LIST_LEAD} `}
          {savedAt === null ? (
            "earlier"
          ) : (
            <>
              {"on "}
              <time dateTime={savedAt.iso ?? undefined} title={savedAt.iso ?? undefined}>
                {savedAt.text}
              </time>
            </>
          )}
          {`. ${INSTALLED_PACKS_KEEP_WORKING}`}
        </p>
      ) : null}

      <div className="kbot-pack-catalogue__body">
        {document === null && error === null ? (
          <p className="kbot-pack-catalogue__loading" role="status" data-testid="pack-catalogue-loading">
            Loading catalogue…
          </p>
        ) : document === null ? (
          <p className="kbot-pack-catalogue__failed" data-testid="pack-catalogue-failed">
            Catalogue not loaded.
          </p>
        ) : packs.length === 0 ? (
          <p className="kbot-pack-catalogue__empty" data-testid="pack-catalogue-empty">
            No catalogue packs. Refresh the catalogue or check the signed feed.
          </p>
        ) : (
          <ul className="kbot-pack-catalogue__list" data-testid="pack-catalogue-list">
            {packs.map((pack) => {
              const busy = busyId === pack.id;
              const feedback = rowFeedback[pack.id];
              const isError =
                feedback !== undefined &&
                !feedback.startsWith("Installed") &&
                !feedback.startsWith("Entitled");
              const isPaid = pack.tier === "paid";
              const isLaunchFamily = isLaunchPackFamilySku(pack.id);
              return (
                <li
                  key={pack.id}
                  className="kbot-pack-catalogue__row"
                  data-testid={`pack-catalogue-row-${pack.id}`}
                  data-launch-family={isLaunchFamily ? LAUNCH_PACK_FAMILY_SKU : undefined}
                >
                  <div className="kbot-pack-catalogue__row-head">
                    <span
                      className="kbot-pack-catalogue__label"
                      data-testid={`pack-catalogue-label-${pack.id}`}
                    >
                      {pack.label ?? pack.id}
                    </span>
                    <span
                      className={
                        "kbot-pack-catalogue__tier" +
                        (isPaid ? " kbot-pack-catalogue__tier--paid" : "")
                      }
                      data-testid={`pack-catalogue-tier-${pack.id}`}
                    >
                      {pack.tier}
                    </span>
                  </div>
                  <span
                    className="kbot-pack-catalogue__id"
                    data-testid={`pack-catalogue-id-${pack.id}`}
                  >
                    {pack.id}
                  </span>
                  {pack.description ? (
                    <p className="kbot-pack-catalogue__description">{pack.description}</p>
                  ) : null}
                  {isLaunchFamily ? (
                    <p
                      className="kbot-pack-catalogue__description"
                      data-testid={`pack-catalogue-launch-honesty-${pack.id}`}
                    >
                      {LAUNCH_PACK_FAMILY_HONESTY}
                    </p>
                  ) : null}
                  <dl className="kbot-pack-catalogue__row-meta">
                    <div>
                      <dt>Version</dt>
                      <dd data-testid={`pack-catalogue-version-${pack.id}`}>
                        {pack.version ?? "—"}
                      </dd>
                    </div>
                  </dl>
                  <div className="kbot-pack-catalogue__actions">
                    {isPaid ? (
                      <button
                        type="button"
                        className="kbot-pack-catalogue__checkout"
                        data-testid={`pack-catalogue-checkout-${pack.id}`}
                        disabled={busy}
                        aria-disabled={busy}
                        aria-busy={busy}
                        onClick={() => {
                          handleCheckout(pack);
                        }}
                      >
                        {busy ? "Checking out…" : "Checkout"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="kbot-pack-catalogue__install"
                        data-testid={`pack-catalogue-install-${pack.id}`}
                        disabled={busy}
                        aria-disabled={busy}
                        aria-busy={busy}
                        onClick={() => {
                          handleInstall(pack);
                        }}
                      >
                        {busy ? "Installing…" : "Install"}
                      </button>
                    )}
                    {feedback ? (
                      <p
                        className={
                          isError
                            ? "kbot-pack-catalogue__error"
                            : "kbot-pack-catalogue__status"
                        }
                        role={isError ? "alert" : "status"}
                        data-testid={
                          isPaid
                            ? `pack-catalogue-checkout-status-${pack.id}`
                            : `pack-catalogue-install-status-${pack.id}`
                        }
                      >
                        {feedback}
                      </p>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {error !== null ? (
          <div
            className="kbot-pack-catalogue__error"
            role="alert"
            data-testid="pack-catalogue-error"
          >
            <p className="kbot-pack-catalogue__error-message">
              Couldn&apos;t reach the pack catalogue. Packs you&apos;ve installed still work.
            </p>
            <button
              type="button"
              className="kbot-pack-catalogue__retry"
              data-testid="pack-catalogue-retry"
              disabled={refreshing}
              aria-busy={refreshing || undefined}
              onClick={load}
            >
              {refreshing ? "Trying again…" : "Try again"}
            </button>
            <details className="kbot-pack-catalogue__error-details">
              <summary>Details</summary>
              <p data-testid="pack-catalogue-error-detail">{error.detail}</p>
            </details>
          </div>
        ) : null}
      </div>
    </section>
  );
}
