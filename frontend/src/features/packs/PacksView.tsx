import { useCallback, useState, type JSX } from "react";
import type { SettingsSection } from "../../shell/route";
import { CommunityIndex } from "./CommunityIndex";
import { PackCatalogue } from "./PackCatalogue";
import { PackLibrary } from "./PackLibrary";
import type { PacksClient } from "./client";
import { PACK_SOURCES } from "./packSources";
import "./PacksView.signal.css";

export type PacksViewProps = {
  client: PacksClient;
  onOpenMarkets?: () => void;
  /** Optional navigation hook to open Settings → Trust & billing / Privacy. */
  onOpenSettings?: (section: SettingsSection) => void;
};

/**
 * First-class Packs destination: signed catalogue, community browse/install,
 * and local library. Starters live on Strategies — never conflated here.
 * Disclosures, telemetry, activation redeem, and refund live in Settings.
 * First-viewport density (docs/ui-density.md): catalogue rows (or short
 * actionable empty) above the fold. Contract: KRELL-SIGNAL-20261010.
 */
export function PacksView({ client, onOpenSettings, onOpenMarkets }: PacksViewProps): JSX.Element {
  // Bumping the key remounts PackLibrary so it re-reads after install.
  const [libraryEpoch, setLibraryEpoch] = useState(0);

  const handleInstalled = useCallback((): void => {
    setLibraryEpoch((value) => value + 1);
  }, []);

  return (
    <div className="kbot-packs-view" data-testid="packs-view">
      <div
        className="kbot-packs-view__first-viewport"
        data-testid="packs-first-viewport"
      >
        <header className="kbot-shell__pagehead">
          <div className="kbot-shell__pagehead-copy">
            <h1 className="kbot-shell__heading">Packs</h1>
            <p className="kbot-shell__pagesub kbot-packs-view__lede">
              Add ready-made strategies to your library from the signed catalogue
              or the community index.
            </p>
          </div>
          {onOpenMarkets ? (
            <button
              type="button"
              onClick={onOpenMarkets}
              title="Open the matching Kalshi or Polymarket contract to import a prediction pack"
            >
              Prediction market packs
            </button>
          ) : null}
        </header>
        <div className="kbot-packs-view__tools">
          <details className="kbot-packs-view__how" data-testid="packs-how-packs-work">
            <summary className="kbot-packs-view__how-summary">How packs work</summary>
            <p className="kbot-packs-view__how-copy">
              For a prediction market pack, open its Kalshi or Polymarket
              contract in Markets. Import the file there and review the
              forecast and simulated capital before starting a paper run.
            </p>
            <p className="kbot-packs-view__how-copy" data-testid="packs-lanes">
              Three pack lanes stay distinct. Krellbot packs come from the
              ed25519-signed catalogue. Community packs come from the unpaid
              community index. Community entries are never paid SKUs. Free
              starters are the read-only starter examples on Strategies.
            </p>
            <ul
              className="kbot-packs-view__sources"
              data-testid="packs-source-legend"
              aria-label="Pack source lanes"
            >
              <li
                data-testid="packs-source-legend-signed_catalogue"
                title={PACK_SOURCES.signed_catalogue.exact}
              >
                <span className="kbot-packs-view__source-badge kbot-packs-view__source-badge--signed">
                  {PACK_SOURCES.signed_catalogue.badge}
                </span>
                <span className="kbot-packs-view__source-copy">
                  {PACK_SOURCES.signed_catalogue.honesty}
                </span>
              </li>
              <li
                data-testid="packs-source-legend-community"
                title={PACK_SOURCES.community.exact}
              >
                <span className="kbot-packs-view__source-badge kbot-packs-view__source-badge--community">
                  {PACK_SOURCES.community.badge}
                </span>
                <span className="kbot-packs-view__source-copy">
                  {PACK_SOURCES.community.honesty}
                </span>
              </li>
              <li
                data-testid="packs-source-legend-starter"
                title={PACK_SOURCES.starter.exact}
              >
                <span className="kbot-packs-view__source-badge kbot-packs-view__source-badge--starter">
                  {PACK_SOURCES.starter.badge}
                </span>
                <span className="kbot-packs-view__source-copy">
                  {PACK_SOURCES.starter.honesty}
                </span>
              </li>
            </ul>
            <p className="kbot-packs-view__how-copy" data-testid="pack-catalogue-honesty">
              {PACK_SOURCES.signed_catalogue.exact} One-click install queues a free
              pack into the local library. Paid packs come with the subscription;
              Checkout on a paid row starts a local entitlement for that one SKU
              on its own (fake processor in CI). This lane is not the community
              index and not starter examples.
            </p>
          </details>
          <div data-testid="packs-settings-note">
            {onOpenSettings ? (
              <button
                type="button"
                data-testid="packs-settings-trust-link"
                title="Review paid pack terms, activate a key or request a refund"
                onClick={() => onOpenSettings("trust")}
              >
                Settings → Trust &amp; billing
              </button>
            ) : (
              <span>Settings → Trust &amp; billing</span>
            )}
          </div>
        </div>
        <PackCatalogue
          client={client}
          onInstalled={handleInstalled}
          onCheckoutPaid={handleInstalled}
        />
      </div>
      <CommunityIndex client={client} onInstalled={handleInstalled} />
      <PackLibrary key={libraryEpoch} client={client} />
    </div>
  );
}
