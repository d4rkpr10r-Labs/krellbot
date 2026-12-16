import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent, type JSX } from "react";
import "./Editor.signal.css";
import "./Editor.saveKeyboard.signal.css";
import { parsePackJson } from "./packJson";
import { PlanBehavior } from "./PlanBehavior";
import { GridReplay } from "./GridReplay";
import { checkedDownload, plainSpot, publicDraft, publicText } from "./packDownload";
import { EditorCsvExport } from "./EditorCsvExport";
import { summarizeDraftState } from "./draftStateLabel";
import type {
  DraftState,
  DraftSummary,
  Pack,
  StrategyClient,
  ValidationError,
} from "./client";
import { OwnedStrategyForm } from "./OwnedStrategyForm";
import { PaperPlanExamples } from "./PaperPlanExamples";
import { StarterPicker } from "./StarterPicker";
import type { StarterExample } from "./StarterPicker.client";
import {
  readOwnedStrategy,
  seedOwnedStrategyForm,
  seedOwnedStrategyPack,
  type OwnedStrategyFormState,
} from "./ownedStrategy";
import {
  buildOwnedDraftCopy,
  copyOriginLabel,
  type OwnedCopyOrigin,
} from "./ownedDraftCopy";
import { ArmedRevisionView } from "./ArmedRevisionView";
import { loadArmedRevision, type ArmedRevision } from "./armedRevision";
import { createLibraryClient, type LibraryClient } from "./libraryClient";
import { createFleetHttpClient, type FleetArmedClient } from "../paper/client";
import { summarizeSaveOutcome } from "./saveOutcomeSummary";

export type { DraftState, DraftSummary, Pack, StrategyClient, ValidationError };

export type LoadedRevision = {
  runnable?: boolean;
  revision_id: string;
  state: DraftState;
  bytes: string;
};

/** A new, unsaved draft seeded from a copied owned revision's real bytes. */
export type CopiedDraft = {
  bytes: string;
  origin: OwnedCopyOrigin;
  originLabel?: string | null;
};

export type EditorProps = {
  client: StrategyClient;
  initial?: LoadedRevision;
  /** Mount-only: seed a fresh draft from copied owned bytes (create path). */
  copiedDraft?: CopiedDraft;
  onRevision?: (summary: DraftSummary, bytes: string) => void;
  /** Handoff a validated revision to Run (paper arming lives exclusively in Run). */
  onOpenInRun?: (revisionId: string) => void;
  /** Research reads the last saved revision from the shell. */
  onOpenResearch?: () => void;
  /**
   * The draft's bytes while it has no saved revision (a picked starter, a
   * copy, a pasted or typed pack), and null once it has one, so the view
   * can explain what the person is looking at.
   */
  onUnsavedDraftChange?: (bytes: string | null) => void;
  /**
   * Armed paper and live runs (M46.A1): with no draft open, Strategies
   * opens the revision a run is using, read-only. Defaults to HTTP clients.
   */
  armedRunsClient?: FleetArmedClient;
  libraryClient?: LibraryClient;
};

const JSON_ONLY_LINE =
  "Edit this strategy's rules in Technical JSON below. The form doesn't cover them.";

/** A visible import refusal. `fromFile` marks refusals produced by a
 * chosen pack file: those are sticky against the Import button and are
 * cleared only by a new file choice or an edit to the raw JSON box. */
type ImportRefusal = {
  message: string;
  fromFile: boolean;
};

/** The draft, client and revision identity an asynchronous Save or
 * Validate started against. Its completion may apply a summary, outcome
 * or error only while that exact scope is still the editor's current
 * one; otherwise the result belongs to a replaced draft and is dropped,
 * never reattached. */
type DraftOpScope = {
  client: StrategyClient;
  lifetime: number;
  revisionId: string | null;
  validateSeq: number | null;
};

function parsePack(text: string): Pack | null {
  try {
    const value = parsePackJson(text);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return value as Pack;
    }
    return null;
  } catch {
    return null;
  }
}

// Replace the bytes and both projections together. Only the current draft
// is retained here. Form edits can remain incomplete without replacing it.
function readDraft(rawJson: string) {
  const currentPack = parsePack(rawJson);
  return { rawJson, currentPack, readableForm: readOwnedStrategy(currentPack) };
}

/**
 * The shipped starter a pack comes from, by the marks every starter carries
 * and Save and Copy as new keep (`author` "krellbot", an `origin` that opens
 * "Shipped starter example."): its pack id, or null. A saved or copied
 * starter is the person's own, not an imported pack.
 */
function starterIdOf(pack: Pack | null): string | null {
  if (
    pack?.author === "krellbot" &&
    typeof pack.origin === "string" &&
    pack.origin.startsWith("Shipped starter example.") &&
    typeof pack.id === "string"
  ) {
    return pack.id;
  }
  return null;
}

function readLabel(pack: Pack | null): string {
  if (!pack) {
    return "";
  }
  const value = pack.label;
  return typeof value === "string" ? value : "";
}

export function Editor({
  client,
  initial,
  copiedDraft,
  onRevision,
  onOpenInRun,
  onOpenResearch,
  onUnsavedDraftChange,
  armedRunsClient,
  libraryClient,
}: EditorProps): JSX.Element {
  const initialRawJson = initial?.bytes ?? copiedDraft?.bytes ?? "";
  const [{ rawJson, currentPack, readableForm }, setDraft] = useState(() => readDraft(initialRawJson));
  // Compare against the editor's bytes at save time. The server may format
  // the pack differently, and typing may continue while the request runs.
  const [savedBytes, setSavedBytes] = useState(initialRawJson);
  const [ownedForm, setOwnedForm] = useState<OwnedStrategyFormState | null>(readableForm);
  const [lastSummary, setLastSummary] = useState<DraftSummary | null>(() => {
    if (!initial) {
      // A copied draft is a NEW draft: no revision identity, no state,
      // no forged validation. Saving it goes through client.create.
      return null;
    }
    return {
      revision_id: initial.revision_id,
      state: initial.state,
      runnable: initial.runnable,
      pack: currentPack ?? {},
      errors: [],
    };
  });
  const [importError, setImportError] = useState<ImportRefusal | null>(null);
  // The pack id of the shipped starter this draft comes from: picked here,
  // or saved or copied from one (its bytes keep the starter's marks). It
  // stays a starter while the person edits it in the form, the label or
  // Technical JSON; a pack with another id pasted over it, a pack file or a
  // fresh owned strategy is not. Only a draft that is not a starter gets the
  // imported-pack ownership line.
  const [starterId, setStarterId] = useState<string | null>(() => starterIdOf(currentPack));
  // True after a starter example seeded the draft: the next Save must
  // create a fresh revision even when an `initial` revision was
  // previously loaded (a starter pick is never a reopen/edit).
  const [fromCopy, setFromCopy] = useState(!!copiedDraft);
  const [seededFresh, setSeededFresh] = useState(false);
  const [saveOutcome, setSaveOutcome] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const saveInFlight = useRef(false);
  // Draft lifetime: bumped by every fresh-draft seed (a chosen pack file,
  // a starter pick), so an asynchronous Save/Validate completion for the
  // replaced draft cannot reattach its revision, outcome, errors or
  // fresh-create identity, and cannot invoke a stale onRevision. Text
  // edits deliberately do NOT bump it: saving the currently edited draft
  // keeps applying its result (existing policy).
  const draftLifetime = useRef(0);
  const seedFreshDraft = (): void => {
    draftLifetime.current += 1;
    setFromCopy(false);
    setRunningCopyOrigin(null);
  };
  // Latest-value mirrors readable from promise continuations after awaits.
  const clientRef = useRef(client);
  clientRef.current = client;
  const lastSummaryRef = useRef(lastSummary);
  const setTrackedLastSummary = (next: DraftSummary | null): void => {
    lastSummaryRef.current = next;
    setLastSummary(next);
  };
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  // Validates have no single-flight lock (existing behavior); each start
  // supersedes any still-pending older attempt's right to apply.
  const validateSeq = useRef(0);
  // Race guard for asynchronous pack-file reads: every draft replacement
  // (a new file read, a textarea edit, a starter pick, the owned form)
  // bumps this token, so a stale read's onload can never overwrite the
  // newer draft content.
  const fileReadToken = useRef(0);
  const invalidatePendingFileRead = (): void => {
    fileReadToken.current += 1;
  };

  // The revision an armed run is using, shown read-only while no draft is
  // open (M46.A1). Read once, on a mount that opened no revision and no
  // copy; a draft the person starts before the read returns wins.
  const [armed, setArmed] = useState<ArmedRevision | null>(null);
  const [runningCopyOrigin, setRunningCopyOrigin] = useState<OwnedCopyOrigin | null>(null);
  const rawJsonRef = useRef(rawJson);
  rawJsonRef.current = rawJson;
  const opensDraft = initial !== undefined || copiedDraft !== undefined;
  const armedSources = useRef<{ runs: FleetArmedClient; library: LibraryClient } | null>(null);
  if (armedSources.current === null) {
    armedSources.current = {
      runs: armedRunsClient ?? createFleetHttpClient(),
      library: libraryClient ?? createLibraryClient(),
    };
  }
  useEffect(() => {
    if (opensDraft || armedSources.current === null) {
      return;
    }
    const { runs, library } = armedSources.current;
    const lifetime = draftLifetime.current;
    let cancelled = false;
    loadArmedRevision(runs, library).then(
      (found) => {
        if (cancelled || found === null) {
          return;
        }
        if (draftLifetime.current !== lifetime || rawJsonRef.current !== "") {
          return;
        }
        setArmed(found);
      },
      () => {
        // An unreadable fleet or library leaves today's empty draft.
      },
    );
    return () => {
      cancelled = true;
    };
    // Mount-only: the Editor remounts for every opened revision or copy.
  }, []);

  const handleMakeRunningCopy = (): void => {
    const running = armed?.revision ?? null;
    if (running === null) {
      return;
    }
    const origin: OwnedCopyOrigin = {
      revision_id: running.revision_id,
      state: running.state,
    };
    const copy = buildOwnedDraftCopy(running.bytes, origin);
    const bytes = copy?.bytes ?? running.bytes;
    const draft = readDraft(bytes);
    invalidatePendingFileRead();
    seedFreshDraft();
    setStarterId(starterIdOf(draft.currentPack));
    setOwnedForm(draft.readableForm);
    setDraft(draft);
    setTrackedLastSummary(null);
    setSeededFresh(true);
    setImportError(null);
    setSaveOutcome(null);
    setSaveError(null);
    setValidateError(null);
    setRunningCopyOrigin(origin);
    setArmed(null);
  };
  const [validateError, setValidateError] = useState<string | null>(null);

  const labelValue = readLabel(currentPack);
  // The form is offered only when the current pack is exactly the supported
  // subset. Anything else (imported, nested, extra indicators) keeps its
  // bytes untouched; the user is told instead of the pack being rewritten.
  const formSupported = rawJson.trim() === "" || readableForm !== null;
  // Unreadable JSON mid-edit leaves a starter a starter.
  const starterDraft =
    starterId !== null && (currentPack === null || currentPack.id === starterId);

  // Until the draft has a saved revision, its own bytes are what the
  // explanation beside the Editor describes.
  const unsavedDraft = lastSummary === null ? rawJson : null;
  const onUnsavedDraftChangeRef = useRef(onUnsavedDraftChange);
  onUnsavedDraftChangeRef.current = onUnsavedDraftChange;
  useEffect(() => {
    onUnsavedDraftChangeRef.current?.(unsavedDraft);
  }, [unsavedDraft]);

  const handleStartOwnedStrategy = (): void => {
    // An explicit fresh-owned seed starts a NEW draft, exactly like a
    // starter pick or a chosen pack file: the previously-loaded or
    // just-saved revision identity is dropped so the next Save creates
    // through client.create instead of editing the old parent (whose
    // different generated pack id the backend rightly refuses), the
    // lifetime bump drops still-pending Save/Validate completions for
    // the replaced draft, and its outcome/error surfaces do not leak
    // into the fresh one.
    const form = seedOwnedStrategyForm();
    const pack = seedOwnedStrategyPack(form.name);
    invalidatePendingFileRead();
    seedFreshDraft();
    setStarterId(null);
    setOwnedForm({ ...form, id: pack.id as string });
    setTrackedLastSummary(null);
    setSeededFresh(true);
    setImportError(null);
    setSaveOutcome(null);
    setSaveError(null);
    setValidateError(null);
    setDraft(readDraft(JSON.stringify(pack, null, 2)));
  };

  const handleOwnedApply = (pack: Pack | null): void => {
    if (!pack) {
      // Invalid form state: keep the last good payload in the JSON view so
      // Save still sends a pack the schema accepts.
      return;
    }
    invalidatePendingFileRead();
    setDraft(readDraft(JSON.stringify(pack, null, 2)));
  };

  const handleLabelChange = (nextLabel: string): void => {
    invalidatePendingFileRead();
    if (currentPack) {
      const merged: Pack = { ...currentPack, label: nextLabel };
      if (ownedForm) {
        setOwnedForm({ ...ownedForm, name: nextLabel });
      }
      setDraft(readDraft(JSON.stringify(merged, null, 2)));
    } else {
      const seed: Pack = { label: nextLabel };
      setDraft(readDraft(JSON.stringify(seed, null, 2)));
    }
  };

  const handleStarterPick = (example: StarterExample): void => {
    // A starter is a seed for a NEW owned copy, never a reopen: the
    // previous revision identity is dropped so the next Save creates a
    // fresh revision through client.create (never edit on the loaded
    // parent), and transient errors from the prior draft do not leak
    // into the seeded one.
    // The form shows the starter when it covers its rules; otherwise one
    // plain line points at Technical JSON.
    invalidatePendingFileRead();
    seedFreshDraft();
    setStarterId(typeof example.pack.id === "string" ? example.pack.id : null);
    const draft = readDraft(JSON.stringify(example.pack, null, 2));
    setOwnedForm(draft.readableForm);
    setDraft(draft);
    setTrackedLastSummary(null);
    setSeededFresh(true);
    setImportError(null);
    setSaveOutcome(null);
    setSaveError(null);
    setValidateError(null);
  };

  const handleRawJsonChange = (text: string): void => {
    invalidatePendingFileRead();
    const draft = readDraft(text);
    setDraft(draft);
    // Only deliberate raw-input intent refreshes the readable form; a
    // blanket effect would erase partial/invalid form typing on rerender.
    setOwnedForm(draft.readableForm);
    if (importError !== null) {
      setImportError(null);
    }
  };

  const requireValidPack = (): Pack | null => {
    if (!currentPack) {
      setImportError({ message: "Invalid JSON", fromFile: false });
      return null;
    }
    if (importError !== null) {
      setImportError(null);
    }
    return currentPack;
  };

  const handleImport = (): void => {
    // Import validates only the raw JSON box; it never reads a file. A
    // refusal that came from a chosen file is sticky against Import:
    // only a new file choice or a textarea edit clears it, so pressing
    // Import preserves the refusal and imports/saves nothing.
    if (importError?.fromFile) {
      return;
    }
    requireValidPack();
  };

  const captureDraftOpScope = (): DraftOpScope => ({
    client,
    lifetime: draftLifetime.current,
    revisionId: lastSummaryRef.current?.revision_id ?? null,
    validateSeq: null,
  });

  const draftOpScopeIsCurrent = (scope: DraftOpScope): boolean =>
    mountedRef.current &&
    clientRef.current === scope.client &&
    draftLifetime.current === scope.lifetime &&
    (lastSummaryRef.current?.revision_id ?? null) === scope.revisionId &&
    (scope.validateSeq === null || validateSeq.current === scope.validateSeq);

  const handleSave = async (): Promise<void> => {
    if (saveInFlight.current) {
      return;
    }
    const pack = requireValidPack();
    if (!pack) {
      return;
    }
    saveInFlight.current = true;
    setSaving(true);
    setSaveOutcome(null);
    setSaveError(null);
    const scope = captureDraftOpScope();
    const parentId = seededFresh
      ? null
      : lastSummary?.revision_id ?? initial?.revision_id;
    try {
      // A client can retain or modify its request. Keep nested fields private
      // to this Save so an edit or retry still reads exactly the displayed bytes.
      const request = structuredClone(pack);
      const summary = parentId
        ? await client.edit(parentId, request)
        : await client.create(request);
      if (!draftOpScopeIsCurrent(scope)) {
        // A newer fresh draft, revision, client or component lifetime
        // superseded this Save: its result stays out of the current
        // editor instead of republishing the replaced draft's revision.
        return;
      }
      setSeededFresh(false);
      setSavedBytes(rawJson);
      if (summary.outcome === "unchanged") {
        setSaveOutcome(summarizeSaveOutcome("unchanged", summary.revision_id).label);
        return;
      }
      if (summary.outcome === "existing") {
        setSaveOutcome(summarizeSaveOutcome("existing", summary.revision_id).label);
      } else if (summary.outcome === "created") {
        setSaveOutcome(summarizeSaveOutcome("created", summary.revision_id).label);
      } else {
        // W3: missing server outcome must not render "Saved new".
        setSaveOutcome(summarizeSaveOutcome("other", summary.revision_id).label);
      }
      setTrackedLastSummary(summary);
      onRevision?.(summary, rawJson);
    } catch (err) {
      if (!draftOpScopeIsCurrent(scope)) {
        return;
      }
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      // Always releases the single-flight lock and the Saving… surface:
      // the replacement must not block the next explicit Save.
      saveInFlight.current = false;
      setSaving(false);
    }
  };

  const handleSaveKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    if (
      event.defaultPrevented ||
      !(event.ctrlKey || event.metaKey) ||
      (event.key !== "s" && event.key !== "S")
    ) {
      return;
    }
    const target = event.target;
    if (
      target instanceof Element &&
      (target.id === "kbot-strategy-editor-json" ||
        target.closest(".kbot-owned-strategy-form input"))
    ) {
      return;
    }
    event.preventDefault();
    if (!event.repeat && !saveInFlight.current) {
      void handleSave();
    }
  };

  const handleValidate = async (): Promise<void> => {
    if (!lastSummary) {
      return;
    }
    const scope: DraftOpScope = {
      ...captureDraftOpScope(),
      validateSeq: ++validateSeq.current,
    };
    setValidateError(null);
    try {
      const summary = await client.validate(lastSummary.revision_id);
      if (!draftOpScopeIsCurrent(scope)) {
        // A newer draft, revision, client, component lifetime or newer
        // validate attempt superseded this one: its result is not
        // reattached to the current editor.
        return;
      }
      setTrackedLastSummary(summary);
      onRevision?.(summary, savedBytes);
    } catch (err) {
      if (!draftOpScopeIsCurrent(scope)) {
        return;
      }
      // Keep the last known revision/state; never imply validation succeeded.
      setValidateError(
        `Validation failed: ${err instanceof Error ? err.message : String(err)}`,
      );
    }
  };

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Reads and seeds the draft from a chosen pack file. The Import button
  // never calls this: only an explicit file selection does. A file that
  // does not parse refuses with "Invalid JSON" on the import-error
  // surface and leaves the current draft untouched; that refusal is
  // sticky against Import until another file is chosen or the raw JSON
  // is edited. After every completed read (success, refusal or read
  // error) the picker's value is cleared so choosing the same file
  // again is a real second read, and a stale read whose draft was
  // replaced meanwhile (new file, textarea edit, starter pick) is
  // discarded by the token guard instead of overwriting it.
  const importPackFile = (file: File): void => {
    const token = ++fileReadToken.current;
    const clearPicker = (): void => {
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    };
    const reader = new FileReader();
    reader.onload = () => {
      clearPicker();
      if (token !== fileReadToken.current) {
        return;
      }
      const text = typeof reader.result === "string" ? reader.result : "";
      const draft = readDraft(text);
      if (!draft.currentPack) {
        setImportError({ message: "Invalid JSON", fromFile: true });
        return;
      }
      // An imported file is a seed for a NEW draft, exactly like a starter
      // pick: the previously-loaded revision identity is dropped so the
      // next Save creates a fresh revision through client.create instead
      // of silently editing the reopened one, and stale outcome/error
      // surfaces from that revision do not leak into the imported draft.
      // Seeding also bumps the draft lifetime, so Save/Validate
      // completions still in flight for the replaced draft are dropped
      // rather than reattaching its revision here.
      seedFreshDraft();
      // A pack file is imported, whatever it says about itself.
      setStarterId(null);
      setOwnedForm(draft.readableForm);
      setTrackedLastSummary(null);
      setSeededFresh(true);
      setImportError(null);
      setSaveOutcome(null);
      setSaveError(null);
      setValidateError(null);
      setDraft(draft);
    };
    reader.onerror = () => {
      clearPicker();
      if (token !== fileReadToken.current) {
        return;
      }
      setImportError({ message: "Could not read pack file", fromFile: true });
    };
    reader.readAsText(file);
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>): void => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    importPackFile(file);
  };

  const [downloadError, setDownloadError] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const editedSinceSave = lastSummary !== null && rawJson !== savedBytes;
  const exactSaved = !!lastSummary && !editedSinceSave
    && ["validated", "deployed"].includes(lastSummary.state)
    && [1.1, 2, 3].includes(lastSummary.pack.schema_version as number);
  const publicV1 = useMemo(() => publicDraft(rawJson, currentPack), [rawJson, currentPack]);
  const downloadText = useRef(rawJson);
  downloadText.current = rawJson;
  const handleExport = async (): Promise<void> => {
    if (downloading || !(exactSaved || publicV1)) return;
    const scope = captureDraftOpScope();
    setDownloadError(false);
    setDownloading(true);
    try {
      const blob = exactSaved && lastSummary
        ? await checkedDownload(lastSummary.revision_id)
        : new Blob([rawJson], { type: "application/json" });
      if (!draftOpScopeIsCurrent(scope) || downloadText.current !== rawJson) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = "pack.json";
        document.body.appendChild(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(url);
      }
    } catch {
      if (draftOpScopeIsCurrent(scope)) setDownloadError(true);
    } finally {
      setDownloading(false);
    }
  };

  const isJoint = lastSummary?.pack.schema_version === 3 && lastSummary.pack.asset_class === "joint";
  const isEvent = lastSummary?.pack.schema_version === 2 && lastSummary.pack.asset_class === "event_contract";
  const isPlan = lastSummary?.pack.schema_version === 1.1;
  const timing = lastSummary?.pack.execution as {limit_model?: unknown; time_exit_bars?: unknown} | undefined;
  const planOnly = isPlan && !lastSummary?.runnable;
  const canOpenInRun =
    lastSummary !== null && lastSummary.state === "validated"
    && (isPlan ? !planOnly && !editedSinceSave : plainSpot(lastSummary.pack) && (!currentPack || plainSpot(currentPack)));
  const execution = lastSummary?.pack.execution;
  const replayKind = isPlan && lastSummary?.state === "validated" && !editedSinceSave &&
    execution && typeof execution === "object"
      ? "margin" in execution ? "margin" : "basket" in execution ? "basket" : "grid" in execution ? "grid" : null
      : null;
  const hasDraft = rawJson.trim() !== "";
  const editorState = useMemo(
    () => ({ occupied: !!(rawJson || ownedForm || lastSummary || importError), unsaved: lastSummary ? null : rawJson }),
    [rawJson, ownedForm, lastSummary, importError],
  );
  const nextStep = !hasDraft && !lastSummary ? "create"
    : !lastSummary || editedSinceSave ? "save"
    : replayKind ? "replay" : canOpenInRun ? "run" : "validate";

  const handleOpenInRun = (): void => {
    if (!canOpenInRun || !lastSummary) {
      return;
    }
    onOpenInRun?.(lastSummary.revision_id);
  };

  // Progressive disclosure: the technical JSON section stays collapsed while
  // the readable form covers the pack. It opens itself exactly when the user
  // needs the raw bytes — an imported unsupported pack (the form will not
  // rewrite it) or a JSON error. Opening is one-way per trigger: a manual
  // collapse afterwards is respected until a new trigger arrives.
  const technicalRef = useRef<HTMLDetailsElement | null>(null);
  useEffect(() => {
    if ((!formSupported || importError !== null) && technicalRef.current) {
      technicalRef.current.open = true;
    }
  }, [formSupported, importError]);

  if (armed !== null) {
    return (
      <section className="kbot-strategy-editor" role="region" aria-label="Running strategy">
        <ArmedRevisionView
          armed={armed}
          onMakeCopy={handleMakeRunningCopy}
          onStartNew={() => setArmed(null)}
        />
      </section>
    );
  }

  return (
    <section
      className="kbot-strategy-editor"
      role="region"
      aria-label="Strategy editor"
      onKeyDown={handleSaveKeyDown}
    >
      <div
        className="kbot-editor-save-status"
        data-testid="editor-save-status"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {saving ? "Saving…" : importError !== null ? (
          <>Invalid <span>JSON</span>; save blocked</>
        ) : saveError !== null ? `Save failed: ${saveError}` : saveOutcome !== null ? "Saved" : ""}
      </div>
      <header className="kbot-strategy-editor__head">
        <div className="kbot-strategy-editor__head-copy">
          <h2 className="kbot-strategy-editor__title">Strategy draft</h2>
          <p className="kbot-strategy-editor__intro">
            Save a draft locally, then validate it for a backtest or paper run.
          </p>
        </div>
        <div className="kbot-strategy-editor__head-actions">
          <button
            type="button"
            className={actionClass(nextStep === "create")}
            title="Replace the draft in the editor with a new strategy"
            onClick={handleStartOwnedStrategy}
          >
            Create new owned strategy
          </button>
        </div>
      </header>
      <div className="kbot-strategy-editor__layout">
        <div className="kbot-strategy-editor__primary">
          <section
            className="kbot-strategy-editor__group"
            aria-labelledby="kbot-strategy-editor-identity-title"
          >
            <header className="kbot-strategy-editor__group-head">
              <h3
                className="kbot-strategy-editor__group-title"
                id="kbot-strategy-editor-identity-title"
              >
                <span className="kbot-strategy-editor__step" aria-hidden="true">
                  1
                </span>
                Strategy identity and readable rules
              </h3>
            </header>
            <div className="kbot-strategy-editor__group-body">
              <StarterPicker onPick={handleStarterPick} compact={hasDraft} />
              <PaperPlanExamples editor={editorState} onPick={handleStarterPick} />
              {ownedForm && formSupported ? (
                <OwnedStrategyForm
                  state={ownedForm}
                  basePack={currentPack}
                  onStateChange={setOwnedForm}
                  onApply={(pack) => handleOwnedApply(pack)}
                />
              ) : null}
              {!formSupported && starterDraft ? (
                <p
                  className="kbot-strategy-editor__json-only"
                  data-testid="owned-strategy-form-json-only"
                >
                  {JSON_ONLY_LINE}
                </p>
              ) : null}
              {!formSupported && !starterDraft ? (
                <p
                  className="kbot-strategy-editor__unsupported"
                  data-testid="owned-strategy-form-unsupported"
                >
                  This pack is not supported by the form. Edit it in Technical
                  JSON below. The form will not rewrite it. Imported pack
                  ownership is not verified.
                </p>
              ) : null}
              {runningCopyOrigin && !copiedDraft ? (
                <p
                  className="kbot-strategy-editor__copy-origin"
                  data-testid="editor-copy-origin"
                >
                  {lastSummary
                    ? `Copied from the running revision ${runningCopyOrigin.revision_id}`
                    : `Copy of the running revision ${runningCopyOrigin.revision_id} — unsaved draft; Save creates a new revision`}
                </p>
              ) : null}
              {copiedDraft && fromCopy ? (
                <p
                  className="kbot-strategy-editor__copy-origin"
                  data-testid="editor-copy-origin"
                >
                  {lastSummary
                    ? `Copied from revision ${copiedDraft.origin.revision_id}`
                    : `${copyOriginLabel(copiedDraft.origin)} — unsaved draft; Save creates a new revision`}
                </p>
              ) : null}
            </div>
          </section>

          <details
            className="kbot-strategy-editor__group kbot-strategy-editor__technical"
            data-testid="editor-technical-section"
            role="region"
            aria-labelledby="kbot-strategy-editor-technical-title"
            ref={technicalRef}
          >
            <summary className="kbot-strategy-editor__technical-summary">
              <span
                className="kbot-strategy-editor__group-title"
                id="kbot-strategy-editor-technical-title"
              >
                <span className="kbot-strategy-editor__chevron" aria-hidden="true" />
                Technical JSON, import and export
              </span>
              <span className="kbot-strategy-editor__group-note">
                Optional
              </span>
            </summary>
            <div className="kbot-strategy-editor__technical-body">
              <p className="kbot-strategy-editor__hint">
                Edit the JSON directly for rules the form cannot display.
                Use each JSON field once per object. Export pack downloads public v1 text. For 1.1 plans, v2 events and v3 joint packs,
                save and validate first to download the exact saved file.
                Remove credentials, private notes and local paths before sharing.
              </p>
              <label
                className="kbot-strategy-editor__field"
                htmlFor="kbot-strategy-editor-label"
              >
                <span className="kbot-strategy-editor__field-label">Label</span>
                <input
                  id="kbot-strategy-editor-label"
                  className="kbot-strategy-editor__input"
                  type="text"
                  value={labelValue}
                  onChange={(event) => handleLabelChange(event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <label
                className="kbot-strategy-editor__field"
                htmlFor="kbot-strategy-editor-json"
              >
                <span className="kbot-strategy-editor__field-label">Raw JSON</span>
                <textarea
                  id="kbot-strategy-editor-json"
                  className="kbot-strategy-editor__textarea"
                  value={rawJson}
                  onChange={(event) => handleRawJsonChange(event.target.value)}
                  spellCheck={false}
                  rows={12}
                  aria-invalid={importError !== null ? "true" : undefined}
                  aria-describedby={importError !== null ? "editor-import-error" : undefined}
                />
              </label>
              <label
                className="kbot-strategy-editor__field"
                htmlFor="kbot-strategy-editor-file"
              >
                <span className="kbot-strategy-editor__field-label">
                  Import pack file
                </span>
                <input
                  id="kbot-strategy-editor-file"
                  ref={fileInputRef}
                  className="kbot-strategy-editor__input"
                  type="file"
                  accept="application/json,.json"
                  onChange={handleFileChange}
                />
              </label>
              <div className="kbot-strategy-editor__actions">
                <button
                  type="button"
                  className="kbot-strategy-editor__action"
                  onClick={handleImport}
                >
                  Import
                </button>
                <button
                  type="button"
                  className="kbot-strategy-editor__action"
                  disabled={downloading || !(exactSaved || publicV1)}
                  onClick={handleExport}
                >
                  Export pack
                </button>
                {downloadError && <p role="alert">Could not verify or download this revision. Check the saved pack and retry.</p>}
                <EditorCsvExport
                  lastSummary={lastSummary && publicText(readLabel(lastSummary.pack)) ? lastSummary : null}
                  currentPack={lastSummary ? lastSummary.pack : null}
                />
              </div>
            </div>
          </details>
          {importError !== null ? (
            <p
              id="editor-import-error"
              className="kbot-strategy-editor__error"
              role="alert"
              data-testid="editor-import-error"
            >
              {importError.message}
            </p>
          ) : null}
        </div>

        <aside className="kbot-strategy-editor__rail">
          <section
            className="kbot-strategy-editor__group"
            aria-labelledby="kbot-strategy-editor-save-title"
          >
            <header className="kbot-strategy-editor__group-head">
              <h3
                className="kbot-strategy-editor__group-title"
                id="kbot-strategy-editor-save-title"
              >
                <span className="kbot-strategy-editor__step" aria-hidden="true">
                  2
                </span>
                Save and validation
              </h3>
            </header>
            <div className="kbot-strategy-editor__group-body">
              {lastSummary ? (
                <p
                  className="kbot-strategy-editor__revision"
                  data-testid="editor-revision-id"
                >
                  revision: {lastSummary.revision_id} (state:{" "}
                  {summarizeDraftState(lastSummary.state).label})
                </p>
              ) : (
                <p className="kbot-strategy-editor__revision kbot-strategy-editor__revision--empty">
                  No saved revision yet — Save creates one.
                </p>
              )}
              {editedSinceSave ? (
                <p role="status" className="kbot-strategy-editor__changed">
                  Unsaved changes. Save to include them in validation, backtests and paper runs.
                </p>
              ) : null}
              {saveOutcome !== null ? (
                <p
                  className="kbot-strategy-editor__outcome"
                  data-testid="editor-save-outcome"
                >
                  {saveOutcome}
                </p>
              ) : null}
              {saveError !== null ? (
                <p
                  className="kbot-strategy-editor__error"
                  role="alert"
                  data-testid="editor-save-error"
                >
                  {saveError}
                </p>
              ) : null}
              {validateError !== null ? (
                <p
                  className="kbot-strategy-editor__error"
                  role="alert"
                  data-testid="editor-validate-error"
                >
                  {validateError}
                </p>
              ) : null}
              {lastSummary?.errors.map((err, index) => (
                <ErrorBlock key={`${err.field ?? "root"}-${index}`} error={err} />
              ))}
              <div className="kbot-strategy-editor__actions">
                <button
                  type="button"
                  className={actionClass(nextStep === "save")}
                  aria-busy={saving}
                  aria-keyshortcuts="Control+S Meta+S"
                  onClick={() => {
                    void handleSave();
                  }}
                >
                  Save
                </button>
                <button
                  type="button"
                  className={actionClass(nextStep === "validate")}
                  onClick={() => {
                    void handleValidate();
                  }}
                  disabled={!lastSummary}
                >
                  Validate
                </button>
              </div>
              <p className="kbot-strategy-editor__hint">
                Save keeps earlier versions. Validate checks the saved rules without starting a run.
              </p>
            </div>
          </section>

          <section
            className="kbot-strategy-editor__group"
            aria-labelledby="kbot-strategy-editor-run-title"
          >
            <header className="kbot-strategy-editor__group-head">
              <h3
                className="kbot-strategy-editor__group-title"
                id="kbot-strategy-editor-run-title"
              >
                <span className="kbot-strategy-editor__step" aria-hidden="true">
                  3
                </span>
                Run this strategy
              </h3>
            </header>
            <div className="kbot-strategy-editor__group-body">
              <p className="kbot-strategy-editor__hint">
                {isJoint
                  ? "Joint v3 pack. Use Markets for isolated paper replay with the matching event recording and spot input."
                  : isEvent
                  ? "Event v2 pack. Open Markets to review prediction market paper execution."
                  : replayKind === "margin"
                  ? "Margin replay only uses recorded observations. Choose forward paper to carry a position across updates."
                  : replayKind === "basket"
                  ? "Basket replay only uses recorded observations. Choose forward paper to keep a shared simulated wallet."
                  : replayKind === "grid"
                  ? "Grid replay only uses recorded observations. Choose forward paper to keep orders across updates."
                  : planOnly && lastSummary?.state === "validated" && !editedSinceSave
                  ? "Spot plan 1.1. Inspection only. This combination cannot start scheduled paper orders or run a replay."
                  : planOnly
                  ? "Spot plan 1.1. Validate to check whether the paper engine supports every instruction."
                  : isPlan && canOpenInRun
                  ? "Recurring paper buys can add to a position. See Operations for each fill or skip. Backtesting is unavailable for this plan."
                  : canOpenInRun
                  ? "Choose a market and simulated balance in Run. Review both before you start."
                  : "Needs a validated revision"}
              </p>
              {replayKind && <p className="kbot-strategy-editor__hint">
                This recording uses an isolated wallet and does not start a scheduled run.
              </p>}
              {isPlan && canOpenInRun && !editedSinceSave && <PlanBehavior execution={execution} />}
              {canOpenInRun && timing?.limit_model === "close_confirmed_v1" && (
                <p className="kbot-strategy-editor__hint">
                  Limits check closed bars and the simulated fill price. Pausing or freezing entries cancels waiting orders on the next tick.
                </p>
              )}
              {canOpenInRun && typeof timing?.time_exit_bars === "number" && (
                <p className="kbot-strategy-editor__hint">
                  Time exit after {timing.time_exit_bars} {timing.time_exit_bars === 1 ? "bar" : "bars"} from the first fill.
                </p>
              )}
              {replayKind && lastSummary && (
                <GridReplay key={lastSummary.revision_id} revision={lastSummary.revision_id} kind={replayKind} pack={lastSummary.pack} />
              )}
              <div className="kbot-strategy-editor__actions">
                <button
                  type="button"
                  className={actionClass(nextStep === "run")}
                  data-testid="editor-open-in-run"
                  onClick={handleOpenInRun}
                  disabled={!canOpenInRun}
                >
                  Open in Run →
                </button>
                {onOpenResearch && canOpenInRun && !isPlan ? (
                  <button
                    type="button"
                    className="kbot-strategy-editor__action"
                    onClick={onOpenResearch}
                  >
                    Backtest in Research
                  </button>
                ) : null}
              </div>
            </div>
          </section>
        </aside>
      </div>
    </section>
  );
}

function actionClass(primary: boolean): string {
  return "kbot-strategy-editor__action" + (primary ? " kbot-strategy-editor__action--primary" : "");
}

function ErrorBlock({ error }: { error: ValidationError }): JSX.Element {
  const field = error.field ?? "<root>";
  const testId = `editor-error-${field.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
  return (
    <p
      className="kbot-strategy-editor__error"
      role="alert"
      data-testid={testId}
    >
      <span className="kbot-strategy-editor__error-field">{field}</span>
      <span className="kbot-strategy-editor__error-sep">: </span>
      <span className="kbot-strategy-editor__error-message">
        {error.message}
      </span>
    </p>
  );
}
