import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
} from "react";
import { EntryFreezeBanner } from "../features/operations/EntryFreeze";
import { createPortal } from "react-dom";
import type { Connection } from "@xyflow/react";
import type {
  PaperArmedRecord,
  PaperClient,
  PaperPosition,
  PaperRunsClient,
  PaperArmedClient,
  FleetArmedClient,
  FleetArmedDeployment,
  PaperStatusSelect,
} from "../features/paper/client";
import { StatusPanel } from "../features/paper/StatusPanel";
import { createHttpClient as createPaperHttpClient } from "../features/paper/client";
import { LastRunsPanel } from "../features/paper/LastRunsPanel";
import { createLastRunsHttpClient } from "../features/paper/client";
import { createPaperFillsExportHttpClient } from "../features/paper/client";
import { ForwardPaperLedgerPanel } from "../features/paper/ForwardPaperLedgerPanel";
import { createForwardPaperLedgerHttpClient } from "../features/paper/client";
import type { ForwardPaperLedgerClient } from "../features/paper/client";
import { CapitalCommitmentsPanel } from "../features/paper/CapitalCommitmentsPanel";
import { ArmedRecordsList } from "../features/paper/ArmedRecordsList";
import { FleetArmedList } from "../features/paper/FleetArmedList";
import { createFleetHttpClient } from "../features/paper/client";
import { PaperPortfolio } from "../features/portfolio/PaperPortfolio";
import { PortfolioHistoryPanel } from "../features/portfolio/PortfolioHistoryPanel";
import { RiskControls } from "../features/portfolio/RiskControls";
import { CapitalPools } from "../features/portfolio/CapitalPools";
import { AssetExposurePanel } from "../features/portfolio/AssetExposurePanel";
import { createPortfolioHttpClient } from "../features/portfolio/client";
import type { PortfolioClient } from "../features/portfolio/client";
import { PredictionRunsPanel } from "../features/markets/PaperMarkets";
import { MarketsView } from "../features/markets/MarketsView";
import { ResearchView } from "../features/research/ResearchView";
import { createHttpClient as createResearchHttpClient } from "../features/research/client";
import type { ResearchClient } from "../features/research/client";
import { Editor } from "../features/strategies/Editor";
import { createHttpClient } from "../features/strategies/client";
import type { StrategyClient } from "../features/strategies/client";
import type { CopiedDraft, LoadedRevision } from "../features/strategies/Editor";
import { SavedStrategyLibrary } from "../features/strategies/SavedStrategyLibrary";
import type {
  LibraryClient,
  OwnedDraftSummary,
} from "../features/strategies/libraryClient";
import { createLibraryClient } from "../features/strategies/libraryClient";
import { buildOwnedDraftCopy } from "../features/strategies/ownedDraftCopy";
import { StrategyExplanation } from "../features/strategies/StrategyExplanation";
import {
  GraphCanvas,
  type GraphCanvasNode,
} from "../features/studio/GraphCanvas";
import { ModePackPicker } from "../features/studio/ModePackPicker";
import { nodesFromPack } from "../features/studio/packNodes";
import {
  addIndicatorNode,
  connectPackNodes,
  deletePackNode,
  edgesFromPack,
  isIndicatorNodeId,
} from "../features/studio/packGraph";
import { applyExecutionEdit } from "../features/studio/executionEdit";
import { StudioNode } from "../features/studio/StudioNode";
import { studioNodeLabel } from "../features/studio/studioNodeLabel";
import { StudioNodeInspector } from "../features/studio/StudioNodeInspector";
import "./StudioGraphAuthoring.signal.css";
import { GuidedRun } from "../features/run-guided/GuidedRun";
import { RunModeSwitch } from "../features/run-guided/RunModeSwitch";
import {
  RUN_SUBTITLE_NEUTRAL,
  guidedRunSubtitle,
  type GuidedPhase,
} from "../features/run-guided/guidedPhase";
import type { RunMode } from "../features/run-guided/runModePersistence";
import { useRunMode } from "../features/run-guided/useRunMode";
import { OperationsView } from "../features/operations/OperationsView";
import { DeployLiveSection } from "../features/deployments/DeployLiveSection";
import { LiveArmConfirm } from "../features/deployments/LiveArmConfirm";
import { LiveGuardrails } from "../features/deployments/LiveGuardrails";
import {
  LivePreflight,
  LivePreflightProvider,
} from "../features/deployments/LivePreflight";
import { liveSectionPosture } from "../features/operations/LiveSection";
import { createHttpClient as createOperationsHttpClient } from "../features/operations/client";
import type {
  AlertRow,
  DeploymentRow,
  OperationsClient,
} from "../features/operations/client";
import { PacksView } from "../features/packs/PacksView";
import { createPacksHttpClient } from "../features/packs/client";
import type { PackLibraryClient, PacksClient } from "../features/packs/client";
import { SettingsView } from "../features/settings/SettingsView";
import { KrellConversationProvider } from "../features/krell/KrellConversationProvider";
import { AskKrellButton, KrellSidePanel, useKrellSheet } from "../features/krell/KrellSidePanel";
import { focusKrellComposer, KrellView } from "../features/krell/KrellView";
import { ensureLoopbackSession } from "../loopbackSession";
import {
  issueReconnectToken,
  recoverCsrf,
  redeemReconnectToken,
  type ReconnectIssue,
} from "../session";
import { Wordmark } from "../components/brand/Wordmark";
import { DisclosureSection } from "../components/disclosure/DisclosureSection";
import { PageHeader } from "../components/page/PageHeader";
import { FirstWinCelebrate } from "../features/onboarding/FirstWinCelebrate";
import {
  isFirstWinCelebrateShown,
  markFirstWinCelebrateShown,
} from "../features/onboarding/firstWinCelebratePersistence";
import { WorkspaceSetupTour } from "../features/onboarding/WorkspaceSetupTour";
import { useGuidedPrompts } from "../features/onboarding/guidedPromptsPersistence";
import {
  clickPaperArmSubmit,
  prepareStarterRevision,
  waitForPaperArmSurface,
} from "../features/onboarding/workspaceSetupTourLaunch";
import {
  adjacentSetupTourStep,
  readWorkspaceSetupTourState,
  writeWorkspaceSetupTourState,
  type WorkspaceSetupTourPersisted,
  type WorkspaceSetupTourStepId,
} from "../features/onboarding/workspaceSetupTourPersistence";
import { releaseCopy } from "../release/releaseCopy";
import { useReleasePolicy } from "../release/ReleasePolicyProvider";
import { AppHome } from "./AppHome";
import { CommandPalette } from "./CommandPalette";
import {
  Inspector,
  selectionFromAlert,
  selectionFromDeployment,
  selectionFromPosition,
  type InspectorSelection,
} from "./Inspector";
import { JobsDrawer } from "./JobsDrawer";
import { paletteShortcutLabel } from "./paletteShortcut";
import { Navigation, type View } from "./Navigation";
import {
  resolveSettingsSectionFromSearch,
  resolveViewFromSearch,
  syncViewToHistory,
  type SettingsSection,
} from "./route";
import { PreviewChip } from "./PreviewChip";
import { StatusStrip } from "./StatusStrip";
import { WorkstationAlerts } from "./WorkstationAlerts";

const WORKLOAD_NODE_COUNT = 200;
const LIVE_TRADING_DOC_URL =
  "https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/live-trading.md";
const STUDIO_SAVE_ERROR_MESSAGE =
  "save execution failed: see server response for status code";

type SearchParams = {
  workload: string | null;
  packParam: string | null;
  venue: string | null;
  pair: string | null;
};

function parseSearch(search: string): SearchParams {
  const params = new URLSearchParams(search);
  return {
    workload: params.get("workload"),
    packParam: params.get("pack"),
    venue: params.get("venue"),
    pair: params.get("pair"),
  };
}

function syntheticWorkloadNodes(): ReadonlyArray<GraphCanvasNode> {
  return Array.from({ length: WORKLOAD_NODE_COUNT }, (_, index) => {
    const id = `w${index}`;
    return {
      id,
      type: "default",
      position: { x: (index % 20) * 40, y: Math.floor(index / 20) * 40 },
      data: {
        timeframe: index % 2 === 0 ? "1h" : "4h",
        label: studioNodeLabel(id),
      },
    };
  });
}

function workloadOnlyNodes(): ReadonlyArray<GraphCanvasNode> {
  return syntheticWorkloadNodes();
}

/** Read and strip `?reconnect=` from the URL (second-browser local re-pair). */
function consumeReconnectToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const url = new URL(window.location.href);
  const token = url.searchParams.get("reconnect");
  if (token === null || !token.trim()) {
    return null;
  }
  url.searchParams.delete("reconnect");
  const next = `${url.pathname}${url.search}${url.hash}`;
  window.history.replaceState(window.history.state, "", next);
  return token.trim();
}

export type WorkstationShellProps = {
  paperClient?: PaperClient;
  researchClient?: ResearchClient;
  strategyClient?: StrategyClient;
  operationsClient?: OperationsClient;
  libraryClient?: LibraryClient;
  packClient?: PacksClient | PackLibraryClient;
};

export function WorkstationShell({
  paperClient,
  researchClient,
  strategyClient,
  operationsClient,
  libraryClient,
  packClient,
}: WorkstationShellProps = {}): JSX.Element {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [starterRequested, setStarterRequested] = useState(false);
  const [openRehearsal, setOpenRehearsal] = useState(false);
  const [searchRevision, setSearchRevision] = useState(0);
  // ``plainWorkload`` / ``workloadWithPack`` and the active view are
  // re-read from the URL whenever history changes (back/forward).
  // Fleet detail deep links also carry ``venue`` + ``pair``.
  const { workload, packParam, venue, pair } = parseSearch(
    typeof window === "undefined" ? "" : window.location.search,
  );
  // ``searchRevision`` is consumed to make this hook reactive to
  // popstate events.
  void searchRevision;
  // ``plainWorkload`` = the synthetic-only 200-node canvas (no pack
  // attached). ``workloadWithPack`` = the 200-node canvas layered on
  // top of a saved pack; editing still operates on the real pack.
  const plainWorkload = workload === "200" && packParam === null;
  const workloadWithPack = workload === "200" && packParam === "1";
  // View comes from ``?view=`` (or workload deep-link / home default).
  // Draft and selection state are not URL-encoded — see ``./route.ts``.
  const [active, setActiveState] = useState<View>(() =>
    resolveViewFromSearch(
      typeof window === "undefined" ? "" : window.location.search,
    ),
  );
  const [settingsSection, setSettingsSectionState] = useState<SettingsSection>(
    () =>
      resolveSettingsSectionFromSearch(
        typeof window === "undefined" ? "" : window.location.search,
      ),
  );
  /** Revision selected by the home starter chooser for the Run arm form. */
  const [preferredArmRevisionId, setPreferredArmRevisionId] = useState<
    string | null
  >(null);
  /**
   * M39.12: a hand-off that arrives with its choices made (the home starter,
   * Editor "Open in Run", the setup tour, a fleet market link, watching a
   * running paper run) shows Advanced for this visit to Run. The stored mode
   * is unchanged; leaving Run or pressing the switch ends the visit's choice,
   * and so does the end of the setup tour when the tour made it.
   */
  const [runVisitAdvanced, setRunVisitAdvanced] = useState(() => {
    const { venue: linkVenue, pair: linkPair } = parseSearch(
      typeof window === "undefined" ? "" : window.location.search,
    );
    return Boolean(linkVenue) && Boolean(linkPair);
  });
  /**
   * M40.8: true while the setup tour is what showed Advanced for this visit.
   * When the tour ends, Run goes back to the person's own mode; a hand-off
   * or the switch takes the visit over from the tour.
   */
  const tourOpenedAdvanced = useRef(false);
  const openRunAdvanced = useCallback((): void => {
    tourOpenedAdvanced.current = false;
    setRunVisitAdvanced(true);
  }, []);
  /** M25.8: brief first-win toast after first successful paper arm. */
  const [firstWinOpen, setFirstWinOpen] = useState(false);
  const celebrateFirstPaperWin = useCallback((): void => {
    if (!isFirstWinCelebrateShown()) {
      markFirstWinCelebrateShown();
      setFirstWinOpen(true);
    }
  }, []);
  const handlePaperArmedChange = useCallback(
    (armed: boolean): void => {
      if (armed) {
        celebrateFirstPaperWin();
      }
    },
    [celebrateFirstPaperWin],
  );
  const handlePaperStatusMutated = useCallback((): void => {
    setOperationsRefreshKey((key) => key + 1);
  }, []);
  const handlePaperArmed = useCallback((): void => {
    setPreferredArmRevisionId(null);
    setOperationsRefreshKey((key) => key + 1);
    celebrateFirstPaperWin();
  }, [celebrateFirstPaperWin]);
  /** M38.16: the Ask Krell side panel; the Krell tab shows the same conversation. */
  const [krellPanelOpen, setKrellPanelOpen] = useState(false);
  // As a phone sheet the panel is modal and everything behind it is inert.
  const krellSheet = useKrellSheet();
  const krellModal = krellPanelOpen && krellSheet;
  const askKrellRef = useRef<HTMLButtonElement>(null);
  /** Where focus goes once the panel has closed (and nothing is inert). */
  const [krellFocus, setKrellFocus] = useState<"ask" | "composer" | null>(null);
  useEffect(() => {
    // The Krell tab already shows the conversation (any route: nav, palette, back).
    if (active === "krell") {
      setKrellPanelOpen(false);
    }
  }, [active]);
  useEffect(() => {
    if (krellFocus === null || krellPanelOpen) {
      return;
    }
    if (krellFocus === "ask") {
      askKrellRef.current?.focus();
    } else {
      focusKrellComposer();
    }
    setKrellFocus(null);
  }, [krellFocus, krellPanelOpen]);
  const navigateTo = useCallback(
    (view: View, section?: SettingsSection): void => {
      // Shell links mount a new page. Do not strand the next view at the
      // previous page’s scroll offset. Browser history restores its own.
      if (window.scrollY > 0) window.scrollTo(0, 0);
      setActiveState(view);
      if (view === "settings" && section) {
        setSettingsSectionState(section);
      }
      // No-ops when the URL already encodes ``view`` (re-clicking the
      // active tab must not stack duplicate history entries).
      syncViewToHistory(view, "push", view === "settings" ? section : undefined);
    },
    [],
  );
  const setActive = useCallback(
    (view: View): void => {
      navigateTo(view);
    },
    [navigateTo],
  );
  /**
   * Bumped when the operator re-selects Run while it is already shown, and
   * when the Armed fleet or the armed records confirm a row command: every
   * Run panel re-reads once (the list that sent it skips while its own
   * re-read runs).
   */
  const [runRefreshKey, setRunRefreshKey] = useState(0);
  const [predictionRefreshKey, setPredictionRefreshKey] = useState(0);
  const handleRunRowCommand = useCallback((): void => {
    setRunRefreshKey((key) => key + 1);
  }, []);
  const handleNavChange = useCallback(
    (view: View): void => {
      // Leaving and returning to Run remounts its panels, which read fresh
      // state. Re-selecting Run keeps them mounted, so ask every Run panel
      // to re-read once: a tick may have changed what they show since.
      if (view === "workstation" && view === active) {
        setRunRefreshKey((key) => key + 1);
      }
      setActive(view);
    },
    [active, setActive],
  );
  const handleSettingsSectionChange = useCallback(
    (section: SettingsSection): void => {
      setSettingsSectionState(section);
      syncViewToHistory("settings", "push", section);
    },
    [],
  );
  const fleetSelect: PaperStatusSelect | null =
    venue !== null &&
    venue !== "" &&
    pair !== null &&
    pair !== ""
      ? { venue, pair }
      : null;
  const [statusSelect, setStatusSelect] = useState<PaperStatusSelect | null>(
    fleetSelect,
  );
  // Bumped on every explicit request for a market: a link on arrival, Back
  // or Forward to one, and the fleet's Open detail or Guided's Watch in
  // Advanced (both push the run's link). Paper status then shows that
  // market even when it is the one already selected and the panel had
  // followed another run after an arm or a stop.
  const [statusSelectRequest, setStatusSelectRequest] = useState(0);
  useEffect(() => {
    setStatusSelect(fleetSelect);
    if (fleetSelect !== null) {
      setStatusSelectRequest((value) => value + 1);
    }
  }, [venue, pair, searchRevision]);
  // A fleet market link (`?view=workstation&venue=&pair=`) opens that
  // market's status, which only Advanced shows. Declared before the effect
  // below so that a link for another view still ends with no visit choice.
  useEffect(() => {
    if (fleetSelect !== null) {
      setRunVisitAdvanced(true);
    }
  }, [venue, pair, searchRevision]);
  useEffect(() => {
    if (active !== "home") setStarterRequested(false);
    if (active !== "workstation") {
      setOpenRehearsal(false);
      setRunVisitAdvanced(false);
      tourOpenedAdvanced.current = false;
    }
  }, [active]);
  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    const onPopState = (): void => {
      setSearchRevision((value) => value + 1);
      setActiveState(resolveViewFromSearch(window.location.search));
      setSettingsSectionState(
        resolveSettingsSectionFromSearch(window.location.search),
      );
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);
  const [connections, setConnections] = useState<ReadonlyArray<Connection>>([]);
  const [savedRevision, setSavedRevision] = useState<LoadedRevision | null>(null);
  // The Editor's draft while it has no saved revision (a picked starter, a
  // copy, pasted rules): Strategies explains it instead of an empty revision.
  const [unsavedDraft, setUnsavedDraft] = useState<string | null>(null);
  const [editedPack, setEditedPack] = useState<Record<string, unknown> | null>(
    null,
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [studioRevisionId, setStudioRevisionId] = useState<string | null>(null);
  const [studioSaveError, setStudioSaveError] = useState<string | null>(null);
  const [studioSaveOutcome, setStudioSaveOutcome] = useState<string | null>(null);
  const [studioLayoutError, setStudioLayoutError] = useState<string | null>(null);
  const [studioGraphError, setStudioGraphError] = useState<string | null>(null);

  // Research lazy-mount + portal host lifecycle.
  // The first time the user visits Research we mark it visited. Once
  // visited, ResearchView stays mounted for the lifetime of this shell
  // instance so its in-flight state (form fields, job id, result,
  // selected bar, refusal alert) survives Studio/Strategies navigation.
  // A stable detached <div> is created once; we move it inside the main
  // pane only while Research is the active view. Off-document the
  // rendered controls are absent from document queries and the
  // accessibility tree, without unmounting their React state.
  const [hasEverVisitedResearch, setHasEverVisitedResearch] = useState(false);
  const researchHostRef = useRef<HTMLDivElement | null>(null);
  const researchDetachedRef = useRef<HTMLDivElement | null>(null);
  if (
    researchDetachedRef.current === null &&
    typeof document !== "undefined"
  ) {
    researchDetachedRef.current = document.createElement("div");
    researchDetachedRef.current.setAttribute("data-kbot-research-portal", "");
  }
  // Keep unsaved editor state just as Research keeps its in-flight form.
  // The stable portal is detached while inactive, so hidden editor controls
  // do not remain in the document, tab order or accessibility tree.
  const [hasEverVisitedEditor, setHasEverVisitedEditor] = useState(false);
  const editorHostRef = useRef<HTMLDivElement | null>(null);
  const pendingEditorReset = useRef(false);
  const editorDetachedRef = useRef<HTMLDivElement | null>(null);
  if (editorDetachedRef.current === null && typeof document !== "undefined") {
    editorDetachedRef.current = document.createElement("div");
  }
  useEffect(() => {
    const detached = editorDetachedRef.current;
    if (!detached) return;
    if (active === "strategies") {
      const host = editorHostRef.current;
      if (host && detached.parentNode !== host) host.appendChild(detached);
      setHasEverVisitedEditor(true);
      if (pendingEditorReset.current) {
        pendingEditorReset.current = false;
        setEditorEpoch((epoch) => epoch + 1);
      }
    } else if (detached.parentNode !== null) {
      detached.parentNode.removeChild(detached);
    }
  }, [active, savedRevision]);

  const researchRevisionKey = savedRevision?.revision_id ?? "__none__";
  const [openedResearchJob, setOpenedResearchJob] = useState<{
    id: string; revisionKey: string;
  } | null>(null);

  useEffect(() => {
    const detached = researchDetachedRef.current;
    const host = researchHostRef.current;
    if (!detached || typeof document === "undefined") {
      return;
    }
    if (active === "research") {
      if (host && detached.parentNode !== host) {
        host.appendChild(detached);
      }
      setHasEverVisitedResearch(true);
      return;
    }
    if (detached.parentNode !== null) {
      detached.parentNode.removeChild(detached);
    }
  }, [active]);

  const savedPack = useMemo(() => {
    if (!savedRevision) {
      return null;
    }
    try {
      const value = JSON.parse(savedRevision.bytes) as unknown;
      if (value && typeof value === "object" && !Array.isArray(value)) {
        return value as Record<string, unknown>;
      }
    } catch {
      return null;
    }
    return null;
  }, [savedRevision]);

  const workingPack = useMemo<Record<string, unknown> | null>(() => {
    if (editedPack) {
      return editedPack;
    }
    return savedPack;
  }, [editedPack, savedPack]);

  const handleIndicatorChange = useCallback(
    (nextPack: Record<string, unknown>): void => {
      setEditedPack(nextPack);
    },
    [],
  );

  const handleAddConnection = useCallback(
    (connection: Connection): void => {
      setConnections((prev) => [...prev, connection]);
      if (!workingPack || !connection.source || !connection.target) {
        return;
      }
      const result = connectPackNodes(
        workingPack,
        connection.source,
        connection.target,
      );
      if (!result.ok) {
        setStudioGraphError(`Connect refused: ${result.reason}`);
        return;
      }
      setStudioGraphError(null);
      if (result.pack !== workingPack) {
        setEditedPack(result.pack);
      }
    },
    [workingPack],
  );

  const handleAddIndicatorNode = useCallback((): void => {
    if (!workingPack) {
      return;
    }
    const result = addIndicatorNode(workingPack);
    if (!result.ok) {
      setStudioGraphError(`Add node refused: ${result.reason}`);
      return;
    }
    setStudioGraphError(null);
    setEditedPack(result.pack);
    if (result.nodeId) {
      setSelectedNodeId(result.nodeId);
      setConnections((prev) => [
        ...prev,
        {
          source: result.nodeId!,
          target: "entry",
          sourceHandle: null,
          targetHandle: null,
        },
      ]);
    }
  }, [workingPack]);

  const handleDeleteSelectedNode = useCallback((): void => {
    if (!workingPack || !selectedNodeId) {
      return;
    }
    const result = deletePackNode(workingPack, selectedNodeId);
    if (!result.ok) {
      setStudioGraphError(`Delete refused: ${result.reason}`);
      return;
    }
    setStudioGraphError(null);
    setEditedPack(result.pack);
    setConnections((prev) =>
      prev.filter(
        (edge) =>
          edge.source !== selectedNodeId && edge.target !== selectedNodeId,
      ),
    );
    setSelectedNodeId(null);
  }, [workingPack, selectedNodeId]);

  const handleDeleteNodes = useCallback(
    (nodeIds: string[]): void => {
      if (!workingPack || nodeIds.length === 0) {
        return;
      }
      let pack = workingPack;
      let refused: string | null = null;
      const removed: string[] = [];
      for (const nodeId of nodeIds) {
        const result = deletePackNode(pack, nodeId);
        if (!result.ok) {
          refused = result.reason;
          continue;
        }
        pack = result.pack;
        removed.push(nodeId);
      }
      if (removed.length === 0) {
        setStudioGraphError(
          refused ? `Delete refused: ${refused}` : "Delete refused",
        );
        return;
      }
      setStudioGraphError(
        refused ? `Delete refused for some nodes: ${refused}` : null,
      );
      setEditedPack(pack);
      const removedSet = new Set(removed);
      setConnections((prev) =>
        prev.filter(
          (edge) =>
            !removedSet.has(edge.source ?? "") &&
            !removedSet.has(edge.target ?? ""),
        ),
      );
      if (selectedNodeId && removedSet.has(selectedNodeId)) {
        setSelectedNodeId(null);
      }
    },
    [workingPack, selectedNodeId],
  );

  const studioNodes = useMemo<ReadonlyArray<GraphCanvasNode>>(() => {
    if (workloadWithPack && workingPack) {
      const packNodes = nodesFromPack(workingPack);
      const seen = new Set(packNodes.map((node) => node.id));
      const filler: GraphCanvasNode[] = [];
      let index = 0;
      while (packNodes.length + filler.length < WORKLOAD_NODE_COUNT) {
        const id = `w${index}`;
        if (!seen.has(id)) {
          filler.push({
            id,
            type: "default",
            position: {
              x: ((index + packNodes.length) % 20) * 40,
              y: Math.floor((index + packNodes.length) / 20) * 40,
            },
            data: {
              timeframe: index % 2 === 0 ? "1h" : "4h",
              label: studioNodeLabel(id),
            },
          });
        }
        index += 1;
      }
      return [...packNodes, ...filler];
    }
    if (plainWorkload) {
      return workloadOnlyNodes();
    }
    if (workingPack) {
      return nodesFromPack(workingPack);
    }
    return [];
  }, [workloadWithPack, plainWorkload, workingPack]);

  const client = useMemo(
    () => strategyClient ?? createHttpClient(),
    [strategyClient],
  );
  const library = useMemo(
    () => libraryClient ?? createLibraryClient(),
    [libraryClient],
  );
  const [libraryOpen, setLibraryOpen] = useState(false);
  // True while Library Reopen/Copy is fetching revision bytes. The open
  // editor stays mounted but inert so mid-wait edits cannot be made and
  // then silently dropped when handleLibraryReopen remounts it.
  const [editorReplaceBusy, setEditorReplaceBusy] = useState(false);
  // The Editor reads ``initial`` at mount only and keeps its own save
  // outcome across its own ``onRevision`` saves, so a reopen remounts
  // it under a fresh key (the ResearchView portal pattern) instead of
  // mutating Editor internals. The key advances on an explicit library
  // reopen / new-strategy / copy-as-new only — never on the Editor's
  // own saves.
  const [editorEpoch, setEditorEpoch] = useState(0);
  // Seeds a NEW draft from a copied owned revision's bytes; remounts
  // the Editor with no revision identity so Save goes through create.
  const [copiedDraft, setCopiedDraft] = useState<CopiedDraft | null>(null);
  const handleLibraryReopen = useCallback(
    (summary: OwnedDraftSummary, bytes: string): void => {
      setCopiedDraft(null);
      setSavedRevision({
        revision_id: summary.revision_id,
        state: summary.state,
        runnable: summary.runnable,
        bytes,
      });
      setEditedPack(null);
      setEditorEpoch((epoch: number) => epoch + 1);
    },
    [],
  );
  const handleLibraryNewStrategy = useCallback((): void => {
    setCopiedDraft(null);
    setSavedRevision(null);
    setEditedPack(null);
    setEditorEpoch((epoch: number) => epoch + 1);
  }, []);
  const handleLibraryCopyAsNew = useCallback(
    (summary: OwnedDraftSummary, bytes: string): void => {
      // Derive the copy from the real fetched bytes; the origin
      // revision's stored bytes/state stay untouched. A parse failure
      // keeps the previous editor contents instead of substituting an
      // empty draft.
      const copy = buildOwnedDraftCopy(bytes, {
        revision_id: summary.revision_id,
        state: summary.state,
        created_at: summary.created_at,
        strategy_id: summary.strategy_id,
        label: summary.label,
      });
      if (!copy) {
        return;
      }
      setSavedRevision(null);
      setEditedPack(null);
      setCopiedDraft({
        bytes: copy.bytes,
        origin: copy.origin,
        originLabel: copy.originLabel,
      });
      setEditorEpoch((epoch: number) => epoch + 1);
    },
    [],
  );
  const loadedEditorFor = useRef<string | null>(null);
  useEffect(() => {
    if (!savedRevision || !client.loadEditor) {
      return;
    }
    if (loadedEditorFor.current === savedRevision.revision_id) {
      return;
    }
    loadedEditorFor.current = savedRevision.revision_id;
    let cancelled = false;
    const seedFromPack = (): void => {
      try {
        const value = JSON.parse(savedRevision.bytes) as unknown;
        if (!value || typeof value !== "object" || Array.isArray(value)) {
          return;
        }
        const derived = edgesFromPack(value as Record<string, unknown>);
        if (derived.length === 0) {
          return;
        }
        setConnections(
          derived.map((edge) => ({
            source: edge.source,
            target: edge.target,
            sourceHandle: null,
            targetHandle: null,
          })),
        );
      } catch {
        // Pack bytes may be unreadable; leave connections empty.
      }
    };
    if (!client.loadEditor) {
      seedFromPack();
      return;
    }
    void client.loadEditor(savedRevision.revision_id).then((editor) => {
      if (cancelled) {
        return;
      }
      if (!Array.isArray(editor.edges) || editor.edges.length === 0) {
        seedFromPack();
        return;
      }
      setConnections(
        editor.edges.flatMap((edge) => {
          if (!edge || typeof edge !== "object") {
            return [];
          }
          const row = edge as { source?: unknown; target?: unknown };
          if (typeof row.source !== "string" || typeof row.target !== "string") {
            return [];
          }
          return [
            {
              source: row.source,
              target: row.target,
              sourceHandle: null,
              targetHandle: null,
            },
          ];
        }),
      );
    });
    return () => {
      cancelled = true;
    };
  }, [savedRevision, client]);
  const research = useMemo(
    () => researchClient ?? createResearchHttpClient(),
    [researchClient],
  );
  // The shell renders again for changes elsewhere, such as navigation and
  // status reads. Research renders again only when one of its own inputs
  // changes: the client, the saved revision, a job opened from Jobs, or the
  // local year its short dates leave out. Its own state updates as before.
  const researchRevisionId = savedRevision?.revision_id ?? null;
  const localYear = new Date(Date.now()).getFullYear();
  const researchView = useMemo(
    () => (
      <ResearchView
        key={researchRevisionKey}
        onOpenStrategies={() => setActive("strategies")}
        onOpenMarkets={() => setActive("markets")}
        openedJob={openedResearchJob?.revisionKey === researchRevisionKey ? openedResearchJob : null}
        client={research}
        revisionId={researchRevisionId}
      />
    ),
    [research, researchRevisionId, researchRevisionKey, openedResearchJob, setActive, localYear],
  );
  // The Editor's inline stop control needs a paper client in production
  // too, where <WorkstationShell /> is mounted with no props: fall back
  // to the same loopback default the Paper tab uses so the inline
  // Disarm/Pause/Resume is available without any caller-side wiring.
  const defaultWorkstationPaperClient = useMemo(
    () => paperClient ?? createPaperHttpClient(),
    [paperClient],
  );
  const paper = defaultWorkstationPaperClient;
  // LastRunsPanel needs listRuns guaranteed at the call site, even when
  // a bare PaperClient prop is injected: layer the runs client on top.
  const paperRuns = useMemo(
    () => Object.assign({}, paper, createLastRunsHttpClient()),
    [paper],
  );
  // M30.3: the paper fills CSV export on Paper runs, its own client.
  const paperFillsExport = useMemo(() => createPaperFillsExportHttpClient(), []);
  const paperLedger: ForwardPaperLedgerClient = useMemo(() => {
    const candidate = paper as PaperClient & Partial<ForwardPaperLedgerClient>;
    if (
      typeof candidate === "object" &&
      candidate !== null &&
      typeof candidate.listForwardLedger === "function"
    ) {
      return candidate as ForwardPaperLedgerClient;
    }
    return createForwardPaperLedgerHttpClient();
  }, [paper]);
  const paperFleet = useMemo((): PaperClient & FleetArmedClient => {
    const candidate = paper as PaperClient & Partial<FleetArmedClient>;
    if (
      typeof candidate === "object" &&
      candidate !== null &&
      typeof candidate.listFleet === "function"
    ) {
      return candidate as PaperClient & FleetArmedClient;
    }
    return Object.assign({}, paper, createFleetHttpClient());
  }, [paper]);
  const handleFleetOpenDetail = useCallback(
    (href: string, nextVenue: string, nextPair: string): void => {
      setStatusSelect({ venue: nextVenue, pair: nextPair });
      setRunVisitAdvanced(true);
      if (typeof window !== "undefined") {
        // Push the fleet detail_href first so ``view`` + market are in
        // the URL; ``setActive`` then no-ops history when view matches.
        window.history.pushState(window.history.state, "", href);
        setSearchRevision((value) => value + 1);
      }
      setActive("workstation");
    },
    [setActive],
  );
  const portfolio: PortfolioClient = useMemo(
    () => createPortfolioHttpClient(),
    [],
  );
  const operations = useMemo(
    () => operationsClient ?? createOperationsHttpClient(),
    [operationsClient],
  );
  const packs: PacksClient = useMemo(() => {
    if (packClient === undefined) {
      return createPacksHttpClient();
    }
    if (
      "listCatalogue" in packClient &&
      "install" in packClient &&
      "startCheckout" in packClient &&
      "requestRefund" in packClient &&
      "listCommunityIndex" in packClient &&
      "installCommunity" in packClient &&
      "openCommunityPack" in packClient &&
      "getTelemetryConsent" in packClient &&
      "setTelemetryConsent" in packClient
    ) {
      return packClient as PacksClient;
    }
    // Legacy PackLibraryClient injects still work for the Strategies
    // toggle; Packs destination gets an honest empty catalogue / community stub.
    return {
      ...packClient,
      listCatalogue: async () => ({
        schema_version: "1",
        catalogue_version: "0",
        updated: null,
        packs: [],
      }),
      install: async () => ({
        ok: false,
        code: "unavailable",
        message: "install unavailable",
      }),
      startCheckout: async (sku: string) => ({
        schema_version: "1",
        status: "unreachable" as const,
        message: "checkout unreachable",
        sku,
        entitlements: [],
        session_id: null,
      }),
      requestRefund: async (sku: string) => ({
        schema_version: "1",
        status: "unreachable" as const,
        message: "refund unreachable",
        sku,
        entitlements: [],
        refund_id: null,
      }),
      listCommunityIndex: async () => ({
        schema_version: "1",
        index_url: "",
        packs: [],
        fetched_at: null,
      }),
      installCommunity: async () => ({
        ok: false,
        code: "unavailable",
        message: "community install unavailable",
      }),
      openCommunityPack: async () => ({
        schema_version: "1",
        source: "community" as const,
        path: "",
        pack: {},
      }),
      getTelemetryConsent: async () => ({
        schema_version: "1",
        enabled: false,
        default_off: true,
        funnel_events: [],
        disclosure: "Telemetry is opt-in and off by default.",
      }),
      setTelemetryConsent: async (enabled: boolean) => ({
        schema_version: "1",
        enabled,
        default_off: true,
        funnel_events: [],
        disclosure: "Telemetry is opt-in and off by default.",
      }),
    };
  }, [packClient]);

  const [bootstrapDone, setBootstrapDone] = useState(false);
  const [bootstrapFailed, setBootstrapFailed] = useState(false);
  const releasePolicy = useReleasePolicy();
  const releaseText = releaseCopy(releasePolicy.paperOnly, releasePolicy.unverified);
  // Deploy's live-only forms (M46.A3): in their normal places once the engine
  // says, for this session, that the release allows live trading; otherwise
  // together in one collapsed section, after the panels that say why.
  const deployLivePosture = liveSectionPosture(null, releasePolicy);
  const ensureReleaseRead = releasePolicy.ensureRead;
  // A recovered or reconnected session may reach another engine build, so
  // the release flag is read again for it (and the last read is dropped).
  const renewReleaseSession = useRef(releasePolicy.renewSession);
  renewReleaseSession.current = releasePolicy.renewSession;
  // The session this shell started can read the flag.
  useEffect(() => {
    if (bootstrapDone && !bootstrapFailed) {
      ensureReleaseRead();
    }
  }, [bootstrapDone, bootstrapFailed, ensureReleaseRead]);
  const [armedDeployments, setArmedDeployments] = useState<
    ReadonlyArray<DeploymentRow>
  >([]);
  const [operationsRefreshKey, setOperationsRefreshKey] = useState(0);
  const prevActiveRef = useRef<View>(active);
  useEffect(() => {
    const previous = prevActiveRef.current;
    prevActiveRef.current = active;
    if (
      active === "home" &&
      (previous === "workstation" || previous === "operations")
    ) {
      setOperationsRefreshKey((key) => key + 1);
    }
  }, [active]);
  const armedPaperRuns = useMemo(
    () => armedDeployments.filter((row) => row.mode === "paper"),
    [armedDeployments],
  );
  const activeRef = useRef(active);
  activeRef.current = active;
  const [setupTour, setSetupTour] = useState<WorkspaceSetupTourPersisted>(
    readWorkspaceSetupTourState,
  );
  const setupTourRef = useRef(setupTour);
  setupTourRef.current = setupTour;
  const guidedPrompts = useGuidedPrompts();
  const [tourLaunchBusy, setTourLaunchBusy] = useState(false);
  const [tourLaunchError, setTourLaunchError] = useState<string | null>(null);
  const revealTourStep = useCallback(
    (
      step: WorkspaceSetupTourStepId,
      options: { navigateWorkspace: boolean },
    ): void => {
      if (step === "workspace") {
        if (options.navigateWorkspace && activeRef.current !== "home") {
          navigateTo("home");
        }
        return;
      }
      if (step === "keys") {
        navigateTo("settings", "keys");
        return;
      }
      // The tour points at the Advanced paper controls.
      tourOpenedAdvanced.current = true;
      setRunVisitAdvanced(true);
      if (activeRef.current !== "workstation") {
        navigateTo("workstation");
      }
    },
    [navigateTo],
  );
  const commitTour = useCallback(
    (next: WorkspaceSetupTourPersisted): void => {
      writeWorkspaceSetupTourState(next);
      setSetupTour(next);
      setTourLaunchError(null);
      if (next.status === "active") {
        revealTourStep(next.stepId, { navigateWorkspace: true });
        return;
      }
      // The tour showed Advanced for its own steps. Ending it on Run (Done or
      // Skip tour) hands Run back to the person's own mode (M39.12): Guided
      // unless they chose Advanced. Nothing is stored for them.
      if (tourOpenedAdvanced.current) {
        tourOpenedAdvanced.current = false;
        setRunVisitAdvanced(false);
      }
    },
    [revealTourStep],
  );
  const tourBooted = useRef(false);
  useEffect(() => {
    if (tourBooted.current) {
      return;
    }
    tourBooted.current = true;
    if (setupTour.status === "active") {
      revealTourStep(setupTour.stepId, { navigateWorkspace: false });
    }
  }, [revealTourStep, setupTour.status, setupTour.stepId]);
  const replaySetupTour = useCallback((): void => {
    if (activeRef.current !== "home") {
      setActive("home");
    }
    commitTour({ status: "active", stepId: "workspace" });
  }, [commitTour, setActive]);
  const launchPaperFromTour = useCallback(async (): Promise<string | null> => {
    // The one-click start drives the Advanced arm control.
    tourOpenedAdvanced.current = true;
    setRunVisitAdvanced(true);
    if (activeRef.current !== "workstation") {
      setActive("workstation");
    }
    const first = await waitForPaperArmSurface(2500);
    if (first === "running") {
      return null;
    }
    if (first === "ready" && clickPaperArmSubmit()) {
      return null;
    }
    try {
      const revisionId = await prepareStarterRevision(client);
      setPreferredArmRevisionId(revisionId);
    } catch (error) {
      return error instanceof Error ? error.message : String(error);
    }
    const second = await waitForPaperArmSurface(5000);
    if (second === "running") {
      return null;
    }
    if (second === "ready" && clickPaperArmSubmit()) {
      return null;
    }
    return "The paper run control is not ready yet. Choose a strategy and a pretend balance, then start the simulation from Run.";
  }, [client, setActive]);
  const startPaperFromTour = useCallback((): void => {
    if (tourLaunchBusy) {
      return;
    }
    setTourLaunchBusy(true);
    setTourLaunchError(null);
    void launchPaperFromTour()
      .then((error) => {
        if (error) {
          setTourLaunchError(error);
        }
      })
      .finally(() => {
        setTourLaunchBusy(false);
      });
  }, [launchPaperFromTour, tourLaunchBusy]);
  const [inspectorSelection, setInspectorSelection] =
    useState<InspectorSelection | null>(null);

  const handleDeploymentSelection = useCallback(
    (record: PaperArmedRecord | null): void => {
      setInspectorSelection(
        record === null ? null : selectionFromDeployment(record),
      );
    },
    [],
  );

  /** Fleet row selection → Inspector deployment context (M16.2 / M7.4). */
  const handleFleetSelection = useCallback(
    (row: FleetArmedDeployment | null): void => {
      if (row === null) {
        setInspectorSelection(null);
        return;
      }
      setInspectorSelection(
        selectionFromDeployment({
          venue: row.venue,
          pair: row.pair,
          mode: row.mode,
          pack_id: row.pack_id,
          entries_paused: row.entries_paused,
        }),
      );
    },
    [],
  );

  const handlePositionSelect = useCallback(
    (position: PaperPosition | null): void => {
      setInspectorSelection(
        position === null ? null : selectionFromPosition(position),
      );
    },
    [],
  );

  const handleAlertSelect = useCallback((alert: AlertRow | null): void => {
    setInspectorSelection(alert === null ? null : selectionFromAlert(alert));
  }, []);

  const handleRecoverSession = useCallback(async (): Promise<{ ok: boolean; error?: string }> => {
    // Only existing-session recovery: never replay the consumed bootstrap token.
    try {
      const ok = await recoverCsrf();
      if (ok) {
        renewReleaseSession.current();
        setBootstrapFailed(false);
        return { ok: true };
      }
      return {
        ok: false,
        error: navigator.onLine
          ? "recovery refused"
          : "recovery refused: browser is offline; reconnect and retry",
      };
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }, []);

  const handleIssueReconnect = useCallback(async (): Promise<ReconnectIssue> => {
    return issueReconnectToken();
  }, []);

  const handleRedeemReconnect = useCallback(
    async (token: string): Promise<{ ok: boolean; error?: string }> => {
      try {
        await redeemReconnectToken(token);
        renewReleaseSession.current();
        setBootstrapFailed(false);
        setBootstrapDone(true);
        return { ok: true };
      } catch (error) {
        return {
          ok: false,
          error: error instanceof Error ? error.message : String(error),
        };
      }
    },
    [],
  );

  useEffect(() => {
    const reconnect = consumeReconnectToken();
    if (reconnect) {
      let cancelled = false;
      void redeemReconnectToken(reconnect)
        .then(() => {
          if (!cancelled) {
            setBootstrapDone(true);
            setBootstrapFailed(false);
          }
        })
        .catch(() => {
          if (!cancelled) {
            setBootstrapDone(true);
            setBootstrapFailed(true);
          }
        });
      return () => {
        cancelled = true;
      };
    }

    // Same one-shot redeem the wizard starts. A reload with the meta
    // already spent recovers CSRF. Failure still mounts the shell.
    let cancelled = false;
    void ensureLoopbackSession().then((ok) => {
      if (cancelled) {
        return;
      }
      setBootstrapDone(true);
      if (!ok) {
        setBootstrapFailed(true);
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (
        event.key.toLowerCase() === "k" &&
        (event.ctrlKey || event.metaKey) &&
        !event.defaultPrevented && !event.isComposing
      ) {
        event.preventDefault();
        if (!document.querySelector('[aria-modal="true"]:not([hidden])')) {
          setPaletteOpen(true);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const studioHasPack = !!savedPack;
  // Studio controls (inspector + save buttons) are visible whenever
  // a saved pack is loaded. ``plainWorkload`` (no pack param) is the
  // synthetic-only mode and never shows them.
  const showStudioControls = studioHasPack && !plainWorkload;

  const handleSaveExecution = useCallback(async (): Promise<void> => {
    const acceptStudioRevision = (revision: LoadedRevision): void => {
      setSavedRevision(revision);
      // Apply explicit Studio replacements when the Editor is next visible,
      // avoiding hidden remounts and their optional catalogue/status reads.
      pendingEditorReset.current = true;
    };
    setStudioSaveError(null);
    setStudioSaveOutcome(null);
    if (!savedRevision || !workingPack) {
      return;
    }
    try {
      const outcome = await applyExecutionEdit(
        savedRevision.revision_id,
        workingPack,
      );
      if (!outcome.revisionId) {
        setStudioSaveError(STUDIO_SAVE_ERROR_MESSAGE);
        return;
      }
      setEditedPack(outcome.pack);
      if (outcome.outcome === "unchanged") {
        // F1 — no save happened; the parent revision id is kept, no
        // validate call, and the savedRevision bytes must not change.
        setStudioSaveOutcome(
          `No change: revision ${outcome.revisionId} kept`,
        );
        return;
      }
      if (outcome.outcome === "existing") {
        // F2 — the edit landed on a different, already-existing
        // revision. Use the server's stored state; do not force draft.
        const existingState =
          outcome.state === "validated" ||
          outcome.state === "deployed" ||
          outcome.state === "archived" ||
          outcome.state === "draft"
            ? outcome.state
            : "draft";
        const existingRevision: LoadedRevision = {
          revision_id: outcome.revisionId,
          state: existingState,
          bytes: JSON.stringify(outcome.pack),
        };
        acceptStudioRevision(existingRevision);
        setStudioRevisionId(outcome.revisionId);
        setStudioSaveOutcome(
          `Selected existing revision ${outcome.revisionId}`,
        );
        if (existingState === "draft") {
          try {
            const validated = await client.validate(outcome.revisionId);
            const validatedRevision: LoadedRevision = {
              revision_id: validated.revision_id,
              state: validated.state,
              bytes: JSON.stringify(validated.pack ?? outcome.pack),
            };
            acceptStudioRevision(validatedRevision);
          } catch {
            // best-effort
          }
        }
        return;
      }
      if (outcome.outcome === "created") {
        const nextRevision: LoadedRevision = {
          revision_id: outcome.revisionId,
          state: "draft",
          bytes: JSON.stringify(outcome.pack),
        };
        acceptStudioRevision(nextRevision);
        setStudioRevisionId(outcome.revisionId);
        setStudioSaveOutcome(`Saved new revision ${outcome.revisionId}`);
        try {
          const validated = await client.validate(outcome.revisionId);
          const validatedRevision: LoadedRevision = {
            revision_id: validated.revision_id,
            state: validated.state,
            bytes: JSON.stringify(validated.pack ?? outcome.pack),
          };
          acceptStudioRevision(validatedRevision);
        } catch {
          // validation is best-effort here; the new revision id is
          // surfaced either way so the e2e can drive the assertion.
        }
        return;
      }
      // W3: a missing server outcome must not be displayed as
      // "Saved new revision". Keep the created-style state handling
      // (select + validate) but render the neutral text. Only
      // outcome === "created" may render "Saved new revision".
      const nextRevision: LoadedRevision = {
        revision_id: outcome.revisionId,
        state: "draft",
        bytes: JSON.stringify(outcome.pack),
      };
      acceptStudioRevision(nextRevision);
      setStudioRevisionId(outcome.revisionId);
      setStudioSaveOutcome(`Saved revision ${outcome.revisionId}`);
      try {
        const validated = await client.validate(outcome.revisionId);
        const validatedRevision: LoadedRevision = {
          revision_id: validated.revision_id,
          state: validated.state,
          bytes: JSON.stringify(validated.pack ?? outcome.pack),
        };
        acceptStudioRevision(validatedRevision);
      } catch {
        // best-effort
      }
    } catch (err) {
      setStudioSaveError(
        err instanceof Error ? err.message : String(err),
      );
    }
  }, [savedRevision, workingPack, client]);

  // M39.12: Guided or Advanced. The stored choice wins; with none, Krell's
  // profile decides on each visit (Guided unless it is advanced).
  const runModeState = useRunMode({
    reading: active === "workstation" && bootstrapDone && !runVisitAdvanced,
  });
  const runMode: RunMode | null = runVisitAdvanced ? "advanced" : runModeState.mode;
  const chooseRunMode = runModeState.choose;
  /** What Guided shows (M41), so the Run subtitle follows it; null while Guided isn't shown. */
  const [guidedPhase, setGuidedPhase] = useState<GuidedPhase | null>(null);
  const handleRunModeChange = useCallback(
    (mode: RunMode): void => {
      tourOpenedAdvanced.current = false;
      setRunVisitAdvanced(false);
      setOpenRehearsal(false);
      chooseRunMode(mode);
    },
    [chooseRunMode],
  );

  const shell = (
    <div
      className={"kbot-shell" + (krellPanelOpen ? " kbot-shell--krell-docked" : "")}
      data-testid="kbot-shell"
      data-bootstrap-done={bootstrapDone ? "1" : "0"}
    >
      <header className="kbot-shell__header" inert={krellModal || undefined}>
        <EntryFreezeBanner />
        <div className="kbot-shell__brandbar">
          <button
            type="button"
            className="kbot-shell__brand"
            data-testid="kbot-shell-brand"
            onClick={() => {
              setActive("home");
            }}
          >
            <Wordmark />
          </button>
          <Navigation active={active} onChange={handleNavChange} />
          <div className="kbot-shell__head-utils">
            <div className="kbot-shell__market-tools">
              <button
                type="button"
                className="kbot-shell__markets"
                data-testid="kbot-shell-markets"
                aria-current={active === "markets" ? "page" : undefined}
                title="Browse Kalshi and Polymarket, check YES/NO prices and test a forecast"
                onClick={() => setActive("markets")}
              >
                Prediction markets
              </button>
              <StatusStrip
                live={bootstrapDone ? undefined : null}
                onDeploymentsChange={setArmedDeployments}
                refreshKey={operationsRefreshKey}
              />
            </div>
            <JobsDrawer
              onOpenResearch={() => setActive("research")}
              onOpenResult={(id) => {
                setOpenedResearchJob({ id, revisionKey: researchRevisionKey });
                setActive("research");
              }}
            />
            <AskKrellButton
              ref={askKrellRef}
              open={krellPanelOpen}
              onToggle={() => {
                // On the Krell tab the conversation is already here.
                if (active === "krell") {
                  focusKrellComposer();
                  return;
                }
                setKrellPanelOpen((open) => !open);
              }}
            />
            <button
              type="button"
              className="kbot-shell__palette-hint"
              data-testid="kbot-shell-palette-hint"
              aria-keyshortcuts="Control+K Meta+K"
              onClick={() => {
                setPaletteOpen(true);
              }}
            >
              <span aria-hidden="true">Search</span>
              <span className="kbot-shell__palette-keys" aria-hidden="true">{paletteShortcutLabel()}</span>
              <span className="kbot-palette__label">Open command palette</span>
            </button>
          </div>
        </div>
      </header>
      <main className="kbot-shell__main" data-page={active} inert={krellModal || undefined}>
        {active === "krell" ? (
          <KrellView
            onTakeTour={replaySetupTour}
            tourFinished={setupTour.status === "completed" || setupTour.status === "skipped"}
            tourActive={setupTour.status === "active"}
          />
        ) : null}
        {active === "home" ? (
          <AppHome
            startWithChooser={starterRequested}
            onStarterShown={() => setStarterRequested(false)}
            onNavigate={(view) => {
              // Home goes to Run only from "Open paper run", shown while a
              // paper run is going: watching it needs Advanced (M39.12).
              if (view === "workstation") {
                openRunAdvanced();
              }
              setActive(view);
            }}
            sessionPending={!bootstrapDone}
            sessionFailed={bootstrapFailed}
            onRecoverSession={handleRecoverSession}
            onRedeemReconnect={
              bootstrapFailed ? handleRedeemReconnect : undefined
            }
            strategyClient={client}
            armedPaperRuns={armedPaperRuns}
            paperClient={paper}
            onReplaySetupTour={guidedPrompts ? replaySetupTour : undefined}
            onStarterReady={({ revisionId }) => {
              setPreferredArmRevisionId(revisionId);
              openRunAdvanced();
              setActive("workstation");
            }}
          />
        ) : null}
        {active === "settings" ? (
          <SettingsView
            section={settingsSection}
            onSectionChange={handleSettingsSectionChange}
            onNavigate={setActive}
            sessionPending={!bootstrapDone}
            sessionFailed={bootstrapFailed}
            onRecoverSession={handleRecoverSession}
            onIssueReconnect={
              bootstrapDone && !bootstrapFailed
                ? handleIssueReconnect
                : undefined
            }
            onRedeemReconnect={
              bootstrapFailed ? handleRedeemReconnect : undefined
            }
            packsClient={packs}
          />
        ) : null}
        {active === "workstation" ? (
          <>
            <PageHeader
              title="Run"
              subtitle={
                runMode === "advanced"
                  ? "Review simulated fills and balances. Pausing new buys leaves your holdings in place."
                  : runMode === "guided"
                    ? // M41: it follows what Guided shows, and never offers to
                      // set up a paper run while one is going.
                      guidedRunSubtitle(guidedPhase)
                    : RUN_SUBTITLE_NEUTRAL
              }
              subtitleTestId="run-page-subtitle"
              actions={<RunModeSwitch mode={runMode} onChange={handleRunModeChange} />}
            />
            {bootstrapDone && !bootstrapFailed ? (
              <div className="paper-overview">
                <PaperPortfolio
                  refreshKey={runRefreshKey + operationsRefreshKey + predictionRefreshKey}
                  onOpenSpot={handleFleetOpenDetail}
                  onOpenContract={(href) => {
                    window.history.pushState(window.history.state, "", href);
                    setActive("markets");
                  }}
                />
                <PredictionRunsPanel
                  onBrowseMarkets={() => setActive("markets")}
                  onRunsChanged={() => setPredictionRefreshKey(key => key + 1)}
                />
              </div>
            ) : null}
            {runMode !== "advanced" ? (
              runMode === "guided" && bootstrapDone ? (
                <GuidedRun
                  paperClient={paperFleet}
                  packsClient={packs}
                  libraryClient={library}
                  armedRunCount={armedPaperRuns.length}
                  onOpenStrategies={() => setActive("strategies")}
                  onAskKrell={() => setKrellPanelOpen(true)}
                  onOpenAgentLimits={() => navigateTo("settings", "agents")}
                  onWatchInAdvanced={openRunAdvanced}
                  onOpenRehearsal={() => {
                    setOpenRehearsal(true);
                    openRunAdvanced();
                  }}
                  onPaperArmed={handlePaperArmed}
                  onOpenRunInAdvanced={handleFleetOpenDetail}
                  onPhaseChange={setGuidedPhase}
                  onStatusMutated={handlePaperStatusMutated}
                />
              ) : (
                <p
                  className="kbot-paper-status__empty"
                  data-testid="run-mode-pending"
                >
                  {bootstrapDone ? "Loading Run…" : "Connecting…"}
                </p>
              )
            ) : (
            <div
              className={
                "kbot-shell__workstation" +
                (inspectorSelection !== null
                  ? " kbot-shell__workstation--with-inspector"
                  : "")
              }
            >
              <div className="kbot-shell__workstation-main">
                {bootstrapDone ? (
                  <>
                    <StatusPanel
                      openRehearsal={openRehearsal}
                      onOpenStrategies={() => setActive("strategies")}
                      client={paper}
                      select={statusSelect}
                      selectRequest={statusSelectRequest}
                      onPositionSelect={handlePositionSelect}
                      positionSelected={
                        inspectorSelection?.kind === "position"
                      }
                      preferredRevisionId={preferredArmRevisionId}
                      onArmedChange={handlePaperArmedChange}
                      onPaperArmed={handlePaperArmed}
                      onStatusMutated={handlePaperStatusMutated}
                      refreshKey={runRefreshKey}
                    />
                    <FleetArmedList
                      client={paperFleet}
                      onOpenDetail={handleFleetOpenDetail}
                      onSelectionChange={handleFleetSelection}
                      unresolvedClient={operations}
                      refreshKey={operationsRefreshKey}
                      runRefreshKey={runRefreshKey}
                      onCommandConfirmed={handleRunRowCommand}
                    />
                    <LastRunsPanel
                      client={paperRuns}
                      refreshKey={runRefreshKey}
                      fillsExport={paperFillsExport}
                    />
                    <DisclosureSection
                      title="Forward paper ledger"
                      summary="Review starts, market checks, simulated fills and refusals in order."
                      badge="Advanced"
                      badgeTone="advanced"
                      defaultOpen={false}
                      storageKey="krellbot.disclosure.paper.forward-ledger"
                      data-testid="paper-forward-ledger-disclosure"
                    >
                      <ForwardPaperLedgerPanel
                        client={paperLedger}
                        refreshKey={runRefreshKey}
                      />
                    </DisclosureSection>
                    {/* M30.4: committed versus free paper cash, behind its own Advanced section; reads only while open. */}
                    <CapitalCommitmentsPanel refreshKey={runRefreshKey} />
                    <WorkstationAlerts
                      client={operations}
                      selectedId={
                        inspectorSelection?.kind === "alert"
                          ? inspectorSelection.id
                          : null
                      }
                      onSelect={handleAlertSelect}
                    />
                    <DisclosureSection
                      title="Portfolio history"
                      summary="Compare balances and simulated fills across runs with a known starting balance."
                      badge="Advanced"
                      badgeTone="advanced"
                      defaultOpen={false}
                      storageKey="krellbot.disclosure.paper.portfolio"
                      data-testid="paper-portfolio-disclosure"
                    >
                      <PortfolioHistoryPanel
                        client={portfolio}
                        refreshKey={runRefreshKey}
                      />
                    </DisclosureSection>
                    {/* M30.9: exposure by asset, next to Portfolio history; reads only while open. */}
                    <AssetExposurePanel refreshKey={runRefreshKey} />
                    <CapitalPools refreshKey={runRefreshKey} Controls={RiskControls} />
                    {/* The shell factory returns PaperClient & PaperRunsClient & PaperArmedClient;
                        an injected legacy client without listArmed renders the
                        truthful unavailable state instead of crashing. */}
                    <DisclosureSection
                      title="Armed paper run records"
                      summary="Select a run to inspect its saved settings."
                      badge="Advanced"
                      badgeTone="advanced"
                      defaultOpen={false}
                      storageKey="krellbot.disclosure.paper.armed-records"
                      data-testid="paper-armed-records-disclosure"
                    >
                      <ArmedRecordsList
                        client={
                          paper as PaperClient &
                            PaperRunsClient &
                            PaperArmedClient
                        }
                        onSelectionChange={handleDeploymentSelection}
                        refreshKey={operationsRefreshKey}
                        runRefreshKey={runRefreshKey}
                        onCommandConfirmed={handleRunRowCommand}
                      />
                    </DisclosureSection>
                  </>
                ) : (
                  <p
                    className="kbot-paper-status__empty"
                    data-testid="status-panel-pending"
                  >
                    Connecting…
                  </p>
                )}
              </div>
              {inspectorSelection !== null ? (
                <aside className="kbot-shell__workstation-aside">
                  <Inspector
                    selection={inspectorSelection}
                    onClose={() => {
                      setInspectorSelection(null);
                    }}
                  />
                </aside>
              ) : null}
            </div>
            )}
          </>
        ) : null}
        {active === "strategies" ? (
          <>
            <PageHeader
              title="Strategies"
              subtitle="Start with a crypto strategy or reopen a saved version from your library."
              actions={
              <button
                type="button"
                className="kbot-shell__library-toggle"
                data-testid="library-toggle"
                aria-pressed={libraryOpen}
                aria-expanded={libraryOpen}
                onClick={() => setLibraryOpen((open) => !open)}
              >
                Library
              </button>
              }
            />
            {libraryOpen ? (
              <SavedStrategyLibrary
                client={library}
                onReopen={handleLibraryReopen}
                onNewStrategy={handleLibraryNewStrategy}
                onCopyAsNew={handleLibraryCopyAsNew}
                onEditorReplaceBusyChange={setEditorReplaceBusy}
              />
            ) : null}
            <div
              ref={editorHostRef}
              data-testid="editor-host"
              aria-busy={editorReplaceBusy || undefined}
            />
            {editorReplaceBusy ? (
              <p
                className="kbot-shell__hint"
                data-testid="editor-reopen-busy"
                role="status"
                aria-live="polite"
              >
                Loading saved revision…
              </p>
            ) : null}
            <StrategyExplanation
              bytes={unsavedDraft ?? savedRevision?.bytes ?? ""}
              revisionId={unsavedDraft !== null ? null : (savedRevision?.revision_id ?? null)}
            />
          </>
        ) : null}
        {active === "packs" ? (
          <PacksView
            onOpenMarkets={() => setActive("markets")}
            client={packs}
            onOpenSettings={(section) => navigateTo("settings", section)}
          />
        ) : null}
        {active === "markets" ? (
          bootstrapFailed ? (
            <>
            <PageHeader title="Prediction markets" />
            <section className="kbot-shell__session-help">
              <p role="alert">Reconnect to the local workstation to load Kalshi and Polymarket.</p>
              <button type="button" onClick={() => setActive("home")}>Reconnect in Workspace</button>
            </section>
            </>
          ) : bootstrapDone ? <MarketsView /> : (
            <p role="status">Connecting to the local workstation…</p>
          )
        ) : null}
        {active === "research" ? (
          <div
            ref={researchHostRef}
            className="kbot-research__host"
            data-testid="research-host"
          />
        ) : null}
        {active === "studio" ? (
          <>
            <PageHeader
              title="Strategy studio"
              titleAside={<PreviewChip view="studio" />}
              subtitle="Inspect how indicators connect to entry and exit rules. Review your changes before saving."
            />
            {!plainWorkload ? (
              <ModePackPicker
                onPick={(pack) => {
                  const body = pack as Record<string, unknown>;
                  setStudioGraphError(null);
                  setStudioSaveError(null);
                  setStudioSaveOutcome(null);
                  setSelectedNodeId(null);
                  setConnections(
                    edgesFromPack(body).map(
                      (edge) =>
                        ({
                          source: edge.source,
                          target: edge.target,
                        }) as Connection,
                    ),
                  );
                  setEditedPack(body);
                  // Create an owned draft so Save execution can validate IR.
                  void client
                    .create(pack)
                    .then((summary) => {
                      setSavedRevision({
                        revision_id: summary.revision_id,
                        state: summary.state,
                        bytes: JSON.stringify(pack),
                      });
                      setEditorEpoch((epoch) => epoch + 1);
                    })
                    .catch((err: unknown) => {
                      setStudioGraphError(
                        err instanceof Error ? err.message : String(err),
                      );
                    });
                }}
              />
            ) : null}
            <GraphCanvas
              nodes={studioNodes as GraphCanvasNode[]}
              edges={connections.flatMap((connection, index) => {
                if (!connection.source || !connection.target) {
                  return [];
                }
                return [
                  {
                    id: `${connection.source}-${connection.target}-${index}`,
                    source: connection.source,
                    target: connection.target,
                  },
                ];
              })}
              onAddConnection={handleAddConnection}
              onSelectNode={setSelectedNodeId}
              onDeleteNodes={
                showStudioControls ? handleDeleteNodes : undefined
              }
              nodeTypes={{ default: StudioNode }}
              emptyMessage={
                !plainWorkload && !workingPack
                  ? "No graph yet. Open a built-in mode or a saved pack."
                  : undefined
              }
            />
            <p
              className="kbot-studio-debug"
              data-testid="studio-node-count"
            >
              {studioNodes.length}
            </p>
            {plainWorkload ? (
              <p
                className="app-home__note-copy kbot-shell__hint"
                data-testid="studio-synthetic-label"
              >
                Synthetic preview canvas — {WORKLOAD_NODE_COUNT} sample nodes
                for load testing, not a saved strategy.
              </p>
            ) : null}
            {workingPack && !plainWorkload ? (
              <p data-testid="studio-pack-id">{String(workingPack.id ?? "")}</p>
            ) : null}
            {studioRevisionId ? (
              <p data-testid="studio-revision-id">
                revision: {studioRevisionId}
              </p>
            ) : null}
            {studioSaveError ? (
              <p
                className="kbot-shell__error"
                role="alert"
                data-testid="studio-save-error"
              >
                {studioSaveError}
              </p>
            ) : null}
            {studioSaveOutcome ? (
              <p
                className="kbot-shell__outcome"
                data-testid="studio-save-outcome"
              >
                {studioSaveOutcome}
              </p>
            ) : null}
            {studioLayoutError ? (
              <p
                className="kbot-shell__error"
                role="alert"
                data-testid="studio-layout-error"
              >
                {studioLayoutError}
              </p>
            ) : null}
            {studioGraphError ? (
              <p
                className="kbot-shell__error"
                role="alert"
                data-testid="studio-graph-error"
              >
                {studioGraphError}
              </p>
            ) : null}
            {showStudioControls ? (
              <>
                <div
                  className="kbot-studio-authoring"
                  data-testid="studio-graph-authoring"
                >
                  <p className="kbot-studio-authoring__eyebrow">Graph authoring</p>
                  <p className="kbot-studio-authoring__hint">
                    Connect an indicator to Entry or Exit. Choose Save execution to check your rules.
                  </p>
                  <div className="kbot-studio-authoring__actions">
                    <button
                      type="button"
                      className="kbot-studio-authoring__primary"
                      data-testid="studio-add-indicator"
                      onClick={handleAddIndicatorNode}
                    >
                      Add indicator
                    </button>
                    <button
                      type="button"
                      className="kbot-studio-authoring__danger"
                      data-testid="studio-delete-node"
                      disabled={
                        !isIndicatorNodeId(
                          workingPack ?? savedPack ?? {},
                          selectedNodeId,
                        )
                      }
                      onClick={handleDeleteSelectedNode}
                    >
                      Delete node
                    </button>
                  </div>
                </div>
                <StudioNodeInspector
                  nodeId={selectedNodeId}
                  pack={workingPack ?? savedPack ?? {}}
                  onChange={handleIndicatorChange}
                />
                <button
                  type="button"
                  data-testid="studio-save-layout"
                  onClick={() => {
                    if (!savedRevision) {
                      return;
                    }
                    setStudioLayoutError(null);
                    const packNodeIds = new Set(
                      nodesFromPack(workingPack ?? savedPack ?? {}).map(
                        (node) => node.id,
                      ),
                    );
                    const layoutEntries = studioNodes
                      .filter((node) => packNodeIds.has(node.id))
                      .map((node) => [node.id, node.position] as const);
                    const layout = Object.fromEntries(layoutEntries);
                    const edges = connections.flatMap((connection) => {
                      if (!connection.source || !connection.target) {
                        return [];
                      }
                      return [{ source: connection.source, target: connection.target }];
                    });
                    void client.saveEditor
                      ?.(savedRevision.revision_id, { layout, edges })
                      .catch((err: unknown) => {
                        setStudioLayoutError(
                          err instanceof Error ? err.message : String(err),
                        );
                      });
                  }}
                >
                  Save layout
                </button>
                <button
                  type="button"
                  data-testid="studio-save-execution"
                  onClick={() => {
                    void handleSaveExecution();
                  }}
                >
                  Save execution
                </button>
              </>
            ) : null}
            <p
              className="kbot-studio-debug"
              data-testid="studio-connection-count"
            >
              Connections: {connections.length}
            </p>
            <p
              className="kbot-studio-debug"
              data-testid="studio-selected-node"
            >
              Selected: {selectedNodeId ?? "(none)"}
            </p>
          </>
        ) : null}
        {active === "operations" ? (
          bootstrapDone ? (
            <OperationsView
              client={operations}
              paperClient={paper}
              onOpenManual={tool => {
                if (tool === "maker") {
                  openRunAdvanced();
                  setActive("workstation");
                } else setActive("strategies");
              }}
              onOpenRun={() => setActive("workstation")}
              onOpenDeploy={() => setActive("deployments")}
            />
          ) : (
            <p
              className="kbot-paper-status__empty"
              data-testid="status-panel-pending"
            >
              Connecting…
            </p>
          )
        ) : null}
        {active === "deployments" ? (
          <>
            <PageHeader
              title="Deploy"
              subtitle={
                <>
                  {releaseText.deployPageSub}{" "}
                  <a href={LIVE_TRADING_DOC_URL} target="_blank" rel="noreferrer">
                    Read the live trading guide
                  </a>
                  .
                </>
              }
            />
            <LivePreflightProvider>
              <LivePreflight formInPanel={deployLivePosture === "live_allowed"} />
              <LiveGuardrails />
              {deployLivePosture === "live_allowed" ? (
                <LiveArmConfirm />
              ) : (
                <DeployLiveSection posture={deployLivePosture} />
              )}
            </LivePreflightProvider>
          </>
        ) : null}
      </main>
      {krellPanelOpen ? (
        <KrellSidePanel
          modal={krellModal}
          onClose={() => {
            setKrellPanelOpen(false);
            setKrellFocus("ask");
          }}
          onOpenTab={() => {
            setKrellPanelOpen(false);
            setKrellFocus("composer");
            setActive("krell");
          }}
        />
      ) : null}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onStartStrategy={() => {
          setStarterRequested(true);
          setActive("home");
        }}
        onOpenRunControls={openRunAdvanced}
        onNavigate={(view, section) => {
          navigateTo(view, section);
          setPaletteOpen(false);
        }}
      />
      {hasEverVisitedEditor && editorDetachedRef.current
        ? createPortal(
            <div
              data-testid="editor-portal-root"
              // Freeze the previous draft for the whole Library revision
              // read: inert blocks focus and edits so they cannot be made
              // and then silently dropped when editorEpoch remounts.
              inert={editorReplaceBusy || undefined}
              aria-hidden={editorReplaceBusy || undefined}
            >
              <Editor
                key={`editor-${editorEpoch}`}
                client={client}
                initial={savedRevision ?? undefined}
                copiedDraft={copiedDraft ?? undefined}
                onOpenResearch={() => setActive("research")}
                onUnsavedDraftChange={setUnsavedDraft}
                onOpenInRun={(revisionId) => {
                  setPreferredArmRevisionId(revisionId);
                  openRunAdvanced();
                  setActive("workstation");
                }}
                onRevision={(summary, bytes) => {
                  setSavedRevision({
                    revision_id: summary.revision_id,
                    state: summary.state,
                    bytes,
                  });
                  setEditedPack(null);
                }}
              />
            </div>,
            editorDetachedRef.current,
          )
        : null}
      {hasEverVisitedResearch && researchDetachedRef.current
        ? createPortal(researchView, researchDetachedRef.current)
        : null}
      {/* The tour (portaled outside the inert header and main) waits while the
          Krell sheet is modal, and comes back when it closes. */}
      {setupTour.status === "active" && !krellModal && typeof document !== "undefined"
        ? createPortal(
            <WorkspaceSetupTour
              stepId={setupTour.stepId}
              paperArmed={armedPaperRuns.length > 0}
              launchBusy={tourLaunchBusy}
              launchError={tourLaunchError}
              onBack={() => {
                commitTour({
                  status: "active",
                  stepId: adjacentSetupTourStep(setupTourRef.current.stepId, -1),
                });
              }}
              onNext={() => {
                commitTour({
                  status: "active",
                  stepId: adjacentSetupTourStep(setupTourRef.current.stepId, 1),
                });
              }}
              onStartPaper={startPaperFromTour}
              onComplete={() => {
                commitTour({ status: "completed", stepId: "run" });
              }}
              onDismiss={() => {
                commitTour({
                  status: "skipped",
                  stepId: setupTourRef.current.stepId,
                });
              }}
            />,
            document.body,
          )
        : null}
      <FirstWinCelebrate
        open={firstWinOpen}
        onDismiss={() => {
          setFirstWinOpen(false);
        }}
      />
    </div>
  );

  // One Krell conversation for the tab and the panel; nothing is read
  // until one of them is first shown.
  return (
    <KrellConversationProvider surface={active === "krell" ? "tab" : krellPanelOpen ? "panel" : null}>
      {shell}
    </KrellConversationProvider>
  );
}
