/**
 * The connect wizard (M39.11): the one way to connect Krell's brain, on the
 * Krell tab, in first run ("Meet Krell") and in Settings → AI model.
 * Contract: KRELL-SIGNAL-20261010.
 *
 * 1. "Give Krell a brain": the owner's positioning copy, with Skip.
 * 2. Provider and key (or a sign-in) on one screen. Providers sit in the
 *    brain guide's tiers, with each tier's label and reason and each
 *    provider's one line, all from `GET /api/v1/ai/brain-guide`.
 * 3. The model, from the provider's own list (the draft form of
 *    `POST /api/v1/ai/models`, so nothing is stored yet). Recommended
 *    classes first, each with the guide's strengths, trade-offs, speed and
 *    cost; search for the rest. "Enter a model ID" shows only when the
 *    provider has no list (`listed: false`), or for a sign-in, which has no
 *    key to list with yet.
 * 4. Test: the existing add route (which runs the existing connection
 *    check), or the existing sign-in flow and then the check. Finish
 *    activates the new connection and hands back to wherever the wizard
 *    was opened.
 *
 * The key is read from its field on Next, held in a ref (never in React
 * state, the DOM after that, or browser storage) and sent only in the draft
 * listing and the add. It is dropped on Finish, on a provider change and
 * when the wizard goes away.
 *
 * No stray connection: a connection the wizard stored but did not finish is
 * removed with the existing delete route (which also deletes its keychain
 * entry) on Back from screen 4, on a retry, on Skip or Cancel, and on
 * unmount, including one whose add answers after the person left. Before it
 * removes one, the wizard reads the connections again: one that became the
 * active connection some other way is kept, as finished; so is one found
 * active when the page becomes visible again. When the page goes away
 * (reload, close) the same delete is sent with `keepalive`, best effort,
 * with a cancel for a sign-in still waiting; if the page then comes back
 * from the back/forward cache, the wizard returns to the model screen to
 * test again. "Ready for Krell" shows only once the new connection is the
 * active one.
 */
import { checkFreeChoice, eligibleChoices } from "./freeChoice";
import { useEffect, useId, useRef, useState, type JSX, type ReactNode } from "react";
import {
  activateConnection,
  addConnection,
  getBrainGuide,
  listConnections,
  listDraftModels,
  listProviders,
  markChatgptWelcome,
  probeConnection,
  listFreeChoices,
  type FreeChoice,
  removeConnection,
  removeConnectionOnLeave,
  cancelSigninOnLeave,
  type AiBrainGuide,
  type AiCapability,
  type AiConnection,
  type AiGuideVariant,
  type AiModelInfo,
  type AiModelListing,
  type AiProbe,
  type AiProvider,
} from "../settings/aiClient";
import {
  CHATGPT_NOTE,
  CHATGPT_PLAN_DISABLED,
  CLAUDE_NOTE,
  COPY_TOOLS,
  ChatgptWelcome,
  LOOPBACK_HINT,
  SIGNIN_NOTE,
  SigninWaiting,
  capabilityCopy,
  continueAsLabel,
  disclosureFor,
} from "../settings/AiConnectForm";
import { filterModels, groupProviders, sectionModels, type ModelGroup } from "./brainGuide";
import { useAiSignin, type SigninRequest } from "./useAiSignin";
import "./aiConnect.css";

/** Owner decision 4 (M39), word for word. */
export const BRAIN_COPY = "Your AI is Krell's brain. It's optional, but it unlocks Krell and Krellbot's AI features.";
export const STEP_COUNT = 4;

const TITLES: Record<Step, string> = {
  1: "Give Krell a brain",
  2: "Choose your AI",
  3: "Choose a model",
  4: "Test the connection",
};

const EXPLAIN: Record<Step, string | null> = {
  1: null,
  2: "Pick a provider, then add your key or sign in.",
  3: "Pick the model Krell thinks with.",
  4: "Krellbot sends the model one short test.",
};

const RECOMMENDED_LABEL = "Recommended for Krell";
const OTHER_LABEL = "Other models";
const ALL_LABEL = "Models";
const COPY_WORKS = "It works. Krell can use this model and its tools.";
const KEY_HELD = "Your key is held until you finish. Enter a new one to replace it.";
const KEY_MISSING = "Enter your API key.";
const BASE_URL_MISSING = "Enter the endpoint's base URL.";
const NO_LIST_REASONS: Record<string, string> = {
  no_model_list: "This endpoint doesn't list its models, so enter the model ID it uses.",
  chatgpt_models_not_allowed: "ChatGPT doesn't share its model list for this sign-in, so enter the model ID to use.",
};
const NO_LIST_FALLBACK = "Krellbot can't get a model list here, so enter the model ID to use.";
/** When the listing failed or came back empty: the ID can still be typed, and screen 4 tests it. */
const LIST_FAILED_REASON = "Krellbot couldn't get the model list. Enter the model ID; the next screen tests it.";
/** A key that may chat but not list: the engine's "rejected the credential" would say too much here. */
const LIST_NOT_ALLOWED = "The provider didn't share its model list with this key.";
/** Back from the back/forward cache after the leave-delete removed the tested connection. */
export const LEFT_NOTICE = "The test connection was removed when you left. Test again.";

export type Step = 1 | 2 | 3 | 4;

type Method = { kind: "key" } | { kind: "openrouter" } | { kind: "chatgpt"; account?: string };

type Listing =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "failed"; message: string }
  | { status: "ready"; listing: AiModelListing };

type Test =
  | { status: "idle" }
  | { status: "running" }
  | { status: "refused"; message: string }
  | { status: "checked"; connection: AiConnection; probe: AiProbe }
  | { status: "plan_disabled" }
  | { status: "ready"; connection: AiConnection };

export type ConnectWizardProps = {
  /** Finish: the new connection is now the active one and Krell is ready on it. */
  onConnected(conn: AiConnection): void;
  /** The wizard stored a connection (it is not finished yet). Use it to refresh views. */
  onAdded?(conn: AiConnection, probe: { capability: AiCapability; message: string }): void;
  /**
   * The id of a connection the wizard has just stored, before its check
   * answers: views that list connections hide it until Finish or Cancel.
   */
  onStored?(connectionId: string): void;
  /** The screen now shown, on first show and on every move. */
  onStep?(step: Step): void;
  /** Screen 1's Skip, shown only when this is given. Nothing has been stored. */
  onSkip?(): void;
  /** Leave the wizard from any screen; an unfinished connection is removed. */
  onCancel?(): void;
  /** Settings → AI model starts at the provider screen. */
  startAt?: 1 | 2;
  /** The step title's heading level in its page. */
  headingLevel?: 2 | 3;
  /** Focus the title on first show too: the person asked for the wizard (it replaced the button they pressed). */
  focusOnShow?: boolean;
  /** Screen 1's Next in the secondary style: the page around it already has its one primary button. */
  quietStart?: boolean;
};

type RemoveOutcome =
  | { outcome: "removed" }
  | { outcome: "kept"; connection: AiConnection }
  | { outcome: "failed"; message: string };

/**
 * Delete a connection the wizard made, unless it is now the active one (made
 * active some other way): that one is kept. A connection already gone counts
 * as removed. When the connections cannot be read, nothing is deleted.
 */
async function removeUnlessActive(id: string): Promise<RemoveOutcome> {
  const listed = await listConnections();
  if (!listed.ok) return { outcome: "failed", message: `${listed.message} (${listed.code})` };
  if (listed.active === id) {
    const connection = listed.connections.find((c) => c.id === id);
    if (connection) return { outcome: "kept", connection };
  }
  const removed = await removeConnection(id);
  if (removed.ok || removed.code === "ai_connection_not_found") return { outcome: "removed" };
  return { outcome: "failed", message: `${removed.message} (${removed.code})` };
}

function isUsable(capability: AiCapability): boolean {
  return capability === "tools" || capability === "chat_only";
}

function contextLine(model: AiModelInfo): string | null {
  return model.contextWindow ? `${model.contextWindow.toLocaleString("en-US")} tokens of context` : null;
}

const FREE_NOTICE =
  "Free models have a daily limit. Some are run by companies that may learn from what you send, including your portfolio details.";

/** The result of the connection check in plain words. "Ready for Krell" only when active. */
function CheckResult(props: { capability: AiCapability; message: string; active: boolean }): JSX.Element {
  const { capability, message, active } = props;
  const text = capability === "tools" ? (active ? COPY_TOOLS : COPY_WORKS) : capabilityCopy(capability, message);
  return (
    <p
      className={capability === "failed" ? "kbot-settings__error" : "kbot-ai-connect__result"}
      role="status"
      data-testid={`ai-capability-${capability}`}
    >
      {text}
    </p>
  );
}

export function ConnectWizard(props: ConnectWizardProps): JSX.Element {
  const {
    onConnected,
    onAdded,
    onStored,
    onStep,
    onSkip,
    onCancel,
    startAt = 1,
    headingLevel = 2,
    focusOnShow = false,
    quietStart = false,
  } = props;
  const ids = useId();
  const [free, setFree] = useState<FreeChoice[] | null>(null);
  const [step, setStep] = useState<Step>(startAt);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const moved = useRef(focusOnShow);

  const [providers, setProviders] = useState<AiProvider[] | null>(null);
  const [providersError, setProvidersError] = useState<string | null>(null);
  const [guide, setGuide] = useState<AiBrainGuide | null>(null);
  const [presetId, setPresetId] = useState("");
  const [method, setMethod] = useState<Method>({ kind: "key" });
  const [baseUrl, setBaseUrl] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const keyInput = useRef<HTMLInputElement>(null);
  // The key typed on screen 2, held only here until Finish or the wizard goes away.
  const heldKey = useRef("");
  const [keyHeld, setKeyHeld] = useState(false);

  const [listing, setListing] = useState<Listing>({ status: "idle" });
  const listingRequest = useRef(0);
  const [model, setModel] = useState("");
  const [query, setQuery] = useState("");

  const [test, setTest] = useState<Test>({ status: "idle" });
  const [busy, setBusy] = useState(false);
  const [planNote, setPlanNote] = useState<string | null>(null);
  const [welcome, setWelcome] = useState<{ connectionId: string; done(): void } | null>(null);
  // Removing the unfinished connection failed: shown on every screen until a later removal works.
  const [removeError, setRemoveError] = useState<string | null>(null);
  // Shown on the model screen after a back/forward cache restore undid the test.
  const [leftNotice, setLeftNotice] = useState<string | null>(null);
  // The leave-delete was sent for the tested connection (pagehide).
  const leftOnHide = useRef(false);
  // The connection this wizard stored and has not finished: removed unless Finish activates it.
  const created = useRef<string | null>(null);
  // Each test attempt has its own number; an answer from an older one is cleaned up, not shown.
  const attempt = useRef(0);
  const mounted = useRef(true);

  const signin = useAiSignin(finishSignin, (connectionId) => {
    // A sign-in that stored its connection after the wizard stopped waiting for it.
    void removeUnlessActive(connectionId);
  });

  useEffect(() => {
    mounted.current = true;
    let live = true;
    void listProviders().then((result) => {
      if (!live) return;
      if (!result.ok) {
        setProvidersError(`${result.message} (${result.code})`);
        return;
      }
      setProviders(result.providers);
    });
    void getBrainGuide().then((result) => {
      // Without the guide the providers and models still show, just not grouped.
      if (live && result.ok) setGuide(result.guide);
    });
    return () => {
      live = false;
      mounted.current = false;
      attempt.current += 1;
      heldKey.current = "";
      const leftover = created.current;
      created.current = null;
      if (leftover) void removeUnlessActive(leftover);
    };
  }, []);

  const groups = groupProviders(providers ?? [], guide);
  const ordered = groups.flatMap((g) => g.providers);
  const provider = ordered.find((p) => p.id === presetId) ?? ordered[0] ?? null;

  useEffect(() => {
    // Moving between screens puts focus on the new title, never on first show.
    if (moved.current) {
      moved.current = false;
      titleRef.current?.focus();
    }
    // Only a move reports; a new onStep callback alone does not.
    onStep?.(step);
  }, [step]);

  /** Note a connection the wizard just stored, so it is removed unless finished. */
  function noteStored(connectionId: string): void {
    created.current = connectionId;
    onStored?.(connectionId);
  }

  // Page events reach the latest render's state through this ref.
  const page = useRef({ hide: (): void => undefined, show: (_persisted: boolean): void => undefined, visible: (): void => undefined });
  page.current = {
    // Reload or close: the unmount never runs, so send the deletes now, best effort.
    hide: () => {
      const leftover = created.current;
      if (leftover) {
        created.current = null;
        leftOnHide.current = true;
        removeConnectionOnLeave(leftover);
      }
      if (signin.flow) cancelSigninOnLeave(signin.flow.flowId);
    },
    // Back from the back/forward cache: the tested connection is gone, so test again.
    show: (persisted) => {
      if (!persisted || !leftOnHide.current) return;
      leftOnHide.current = false;
      attempt.current += 1;
      welcome?.done();
      setWelcome(null);
      setPlanNote(null);
      setTest({ status: "idle" });
      setLeftNotice(LEFT_NOTICE);
      go(free ? 1 : 3);
    },
    // Back in this tab: the connection may have been made active from another one meanwhile.
    visible: () => {
      const id = created.current;
      if (!id) return;
      void listConnections().then((listed) => {
        if (!mounted.current || created.current !== id || !listed.ok || listed.active !== id) return;
        const connection = listed.connections.find((c) => c.id === id);
        if (!connection) return;
        created.current = null;
        finishWith(connection);
      });
    },
  };

  useEffect(() => {
    const onHide = (): void => page.current.hide();
    const onShow = (event: Event): void => page.current.show((event as PageTransitionEvent).persisted === true);
    const onVisibility = (): void => {
      if (document.visibilityState === "visible") page.current.visible();
    };
    window.addEventListener("pagehide", onHide);
    window.addEventListener("pageshow", onShow);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("pagehide", onHide);
      window.removeEventListener("pageshow", onShow);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  function go(next: Step): void {
    moved.current = true;
    setFormError(null);
    // Back to the start, the key is not needed any more.
    if (next === 1) {
      dropKey();
      signin.setError(null);
      if (free) {
        setFree(null);
        setMethod({ kind: "key" });
        setModel("");
      }
    }
    setStep(next);
  }

  function dropKey(): void {
    heldKey.current = "";
    setKeyHeld(false);
    if (keyInput.current) keyInput.current.value = "";
  }

  /**
   * Remove the unfinished connection, if any, unless it became the active
   * connection some other way (Settings, another window): then it is kept,
   * and the wizard finishes with it. `failed` when the engine could not say
   * or refused, so nothing new is added on top of it.
   */
  async function discardCreated(): Promise<"none" | "removed" | "kept" | "failed"> {
    const id = created.current;
    if (!id) return "none";
    created.current = null;
    const result = await removeUnlessActive(id);
    if (result.outcome === "kept") {
      setRemoveError(null);
      finishWith(result.connection);
      return "kept";
    }
    if (result.outcome === "removed") {
      setRemoveError(null);
      return "removed";
    }
    if (created.current === null) created.current = id;
    setRemoveError(result.message);
    return "failed";
  }

  /** The finished state, for a connection that is now the active one. */
  function finishWith(connection: AiConnection): void {
    dropKey();
    const active = { ...connection, active: true };
    if (mounted.current) setTest({ status: "ready", connection: active });
    onConnected(active);
  }

  function changeBaseUrl(value: string): void {
    // A key held for one endpoint must not go to another.
    if (heldKey.current) dropKey();
    setBaseUrl(value);
  }

  function chooseProvider(id: string): void {
    if (id === provider?.id) return;
    setPresetId(id);
    setMethod({ kind: "key" });
    setBaseUrl("");
    dropKey();
    setListing({ status: "idle" });
    setModel("");
    setQuery("");
    setFormError(null);
    signin.setError(null);
  }

  // ---- screen 2 → 3 -------------------------------------------------------

  function nextWithKey(event: React.FormEvent): void {
    event.preventDefault();
    if (!provider) return;
    const typed = keyInput.current?.value ?? "";
    if (keyInput.current) keyInput.current.value = "";
    if (typed) {
      heldKey.current = typed;
      setKeyHeld(true);
    }
    if (provider.custom && !baseUrl.trim()) {
      setFormError(BASE_URL_MISSING);
      return;
    }
    if (provider.credential === "required" && !heldKey.current) {
      setFormError(KEY_MISSING);
      return;
    }
    if (method.kind !== "key") setModel("");
    setMethod({ kind: "key" });
    signin.setError(null);
    go(3);
    void loadModels(provider);
  }

  function nextWithSignin(next: Method): void {
    if (!provider) return;
    dropKey();
    setMethod(next);
    setListing({ status: "idle" });
    setModel((current) => (method.kind === next.kind ? current : ""));
    signin.setError(null);
    go(3);
  }

  async function loadModels(target: AiProvider): Promise<void> {
    const request = ++listingRequest.current;
    setListing({ status: "loading" });
    const result = await listDraftModels({
      preset: target.id,
      apiKey: heldKey.current || undefined,
      baseUrl: target.custom ? baseUrl.trim() : undefined,
    });
    if (!mounted.current || request !== listingRequest.current) return;
    if (!result.ok) {
      const message = result.code === "provider_auth_failed" ? LIST_NOT_ALLOWED : result.message;
      setListing({ status: "failed", message: `${message} (${result.code})` });
      return;
    }
    // A model picked from an earlier list stays picked only if this list still has it.
    if (result.listed) setModel((current) => (result.models.some((m) => m.id === current) ? current : ""));
    setListing({ status: "ready", listing: { models: result.models, listed: result.listed, reason: result.reason } });
  }

  // ---- screen 3 → 4 -------------------------------------------------------

  function signinRequest(): SigninRequest | null {
    if (method.kind === "openrouter") return { kind: "openrouter", model: model.trim() };
    if (method.kind === "chatgpt") return { kind: "chatgpt", model: model.trim(), account: method.account };
    return null;
  }

  function nextToTest(event: React.FormEvent): void {
    event.preventDefault();
    if (!model.trim() || !provider) return;
    setLeftNotice(null);
    go(4);
    const request = signinRequest();
    if (request) void startSignin(request);
    else void runAdd(provider);
  }

  async function runAdd(target: AiProvider): Promise<void> {
    const mine = ++attempt.current;
    setTest({ status: "running" });
    setPlanNote(null);
    signin.setError(null);
    const discarded = await discardCreated();
    if (discarded === "failed" || discarded === "kept") {
      if (mine === attempt.current && discarded === "failed") setTest({ status: "idle" });
      return;
    }
    const added = await addConnection({
      preset: target.id,
      model: model.trim(),
      credential: heldKey.current || undefined,
      baseUrl: target.custom ? baseUrl.trim() || undefined : undefined,
    });
    if (!mounted.current || mine !== attempt.current) {
      // The person left before the add answered: nothing may stay behind.
      if (added.ok) void removeUnlessActive(added.connection.id);
      return;
    }
    if (!added.ok) {
      setTest({ status: "refused", message: `${added.message} (${added.code})` });
      return;
    }
    noteStored(added.connection.id);
    setTest({ status: "checked", connection: added.connection, probe: added.probe });
    onAdded?.(added.connection, added.probe);
  }

  async function startFree(): Promise<void> {
    if (busy) return;
    const mine = ++attempt.current;
    setBusy(true);
    signin.setError(null);
    const catalog = await listFreeChoices();
    if (!mounted.current || mine !== attempt.current) return;
    setBusy(false);
    const choices = catalog.ok ? eligibleChoices(catalog.models) : [];
    if (!choices.length) {
      signin.setError(catalog.ok ? "No suitable free model is available. Try again later." : catalog.message);
      return;
    }
    dropKey();
    setFree(choices);
    setPresetId("openrouter");
    setMethod({ kind: "openrouter" });
    setModel(choices[0].id);
    go(4);
    await startSignin({ kind: "openrouter", model: choices[0].id });
  }

  async function startSignin(request: SigninRequest): Promise<void> {
    if (signin.busy || signin.flow) return;
    const mine = ++attempt.current;
    setTest({ status: "idle" });
    setPlanNote(null);
    signin.setError(null);
    const discarded = await discardCreated();
    if (discarded === "failed" || discarded === "kept" || mine !== attempt.current) return;
    const current = (): boolean => mounted.current && mine === attempt.current;
    await signin.start(request, current);
    // Back while it was starting: stop following it (the start itself opened nothing).
    if (!current()) signin.abandon();
  }

  async function storedConnection(connectionId: string): Promise<AiConnection | undefined> {
    const listed = await listConnections();
    return listed.ok ? listed.connections.find((c) => c.id === connectionId) : undefined;
  }

  function showWelcome(connectionId: string): Promise<void> {
    return new Promise((done) => setWelcome({ connectionId, done }));
  }

  /**
   * A sign-in stored its connection: check it like an add. A ChatGPT sign-in
   * without plan use is not checked (the engine would refuse it); a
   * connection's first plan-enabled sign-in shows the plan welcome first.
   */
  async function finishSignin(
    connectionId: string,
    plan: "enabled" | "disabled" | null,
    isLive: () => boolean,
  ): Promise<void> {
    if (!mounted.current) {
      void removeUnlessActive(connectionId);
      return;
    }
    noteStored(connectionId);
    if (plan === "disabled") {
      setPlanNote(CHATGPT_PLAN_DISABLED);
      setTest({ status: "plan_disabled" });
      const stored = await storedConnection(connectionId);
      if (stored && isLive()) {
        onAdded?.(stored, { capability: stored.capability, message: CHATGPT_PLAN_DISABLED });
      }
      return;
    }
    const current = () => isLive() && mounted.current && created.current === connectionId;
    const probed = free ? await checkFreeChoice(connectionId, free, current) : await probeConnection(connectionId);
    if (!isLive() || (free && !current())) return;
    if (free && !probed.ok) {
      setTest({ status: "refused", message: probed.message });
      return;
    }
    if (free && probed.ok) setModel(probed.connection.model);
    if (!probed.ok) signin.setError(`${probed.message} (${probed.code})`);
    const stored = probed.ok
      ? probed.connection
      : plan === "enabled"
        ? await storedConnection(connectionId)
        : undefined;
    if (stored?.chatgpt?.welcome && isLive()) {
      await showWelcome(connectionId);
      if (!isLive()) return;
    }
    if (probed.ok) {
      const chatgpt = probed.connection.chatgpt;
      const connection = { ...probed.connection, chatgpt: chatgpt && { ...chatgpt, welcome: false } };
      setTest({ status: "checked", connection, probe: probed.probe });
      onAdded?.(connection, probed.probe);
      return;
    }
    const known = stored ?? (await storedConnection(connectionId));
    if (known && isLive()) {
      const probe = { capability: "unprobed" as const, message: probed.message };
      setTest({ status: "checked", connection: known, probe });
      onAdded?.(known, probe);
    }
  }

  async function gotIt(): Promise<void> {
    if (!welcome) return;
    const { connectionId, done } = welcome;
    const marked = await markChatgptWelcome(connectionId);
    if (!marked.ok) signin.setError(`${marked.message} (${marked.code})`);
    setWelcome(null);
    done();
  }

  async function testAgain(): Promise<void> {
    const id = created.current;
    if (!id || busy) return;
    setBusy(true);
    signin.setError(null);
    const probed = await probeConnection(id);
    setBusy(false);
    if (!mounted.current || created.current !== id) return;
    if (!probed.ok) {
      signin.setError(`${probed.message} (${probed.code})`);
      return;
    }
    setTest({ status: "checked", connection: probed.connection, probe: probed.probe });
  }

  async function finish(): Promise<void> {
    const id = created.current;
    if (!id || busy || test.status !== "checked") return;
    setBusy(true);
    signin.setError(null);
    const activated = await activateConnection(id);
    setBusy(false);
    if (!mounted.current || created.current !== id) return;
    if (!activated.ok) {
      signin.setError(`${activated.message} (${activated.code})`);
      return;
    }
    // Finished: the connection is Krell's now, so nothing removes it.
    created.current = null;
    dropKey();
    const connection = { ...activated.connection, active: true };
    setTest({ status: "ready", connection });
    onConnected(connection);
  }

  // ---- leaving ------------------------------------------------------------

  async function backFromTest(): Promise<void> {
    attempt.current += 1;
    signin.abandon();
    // A finisher waiting on the plan welcome must not wait forever.
    welcome?.done();
    setWelcome(null);
    setPlanNote(null);
    setTest({ status: "idle" });
    go(free ? 1 : 3);
    await discardCreated();
  }

  function skip(): void {
    attempt.current += 1;
    dropKey();
    void discardCreated();
    onSkip?.();
  }

  function cancel(): void {
    attempt.current += 1;
    signin.abandon();
    dropKey();
    void discardCreated();
    onCancel?.();
  }

  // ---- rendering ----------------------------------------------------------

  const Heading = headingLevel === 3 ? "h3" : "h2";
  const working = busy || signin.busy || signin.flow !== null || test.status === "running";

  const backButton = (onClick: () => void, disabled = false): JSX.Element => (
    <button
      type="button"
      className="kbot-settings__btn kbot-ai-connect__btn"
      data-testid="ai-connect-back"
      onClick={onClick}
      disabled={disabled}
    >
      Back
    </button>
  );
  const cancelButton = onCancel ? (
    <button
      type="button"
      className="kbot-settings__btn kbot-ai-connect__btn"
      data-testid="ai-connect-cancel"
      onClick={cancel}
      disabled={busy}
    >
      Cancel
    </button>
  ) : null;

  function errorLine(message: string | null): ReactNode {
    return message ? (
      <p className="kbot-settings__error" role="alert">
        {message}
      </p>
    ) : null;
  }

  function introScreen(): JSX.Element {
    const router = providers?.find((p) => p.id === "openrouter" && p.signin === "openrouter");
    const refusal = router?.signinUnavailable ?? signin.unavailable.openrouter;
    return (
      <div className="kbot-ai-connect__screen" data-testid="ai-connect-intro">
        <p className="kbot-ai-connect__lead">{BRAIN_COPY}</p>
        {guide && guide.criteria.length > 0 ? (
          <ul className="kbot-ai-connect__criteria" data-testid="ai-connect-criteria">
            {guide.criteria.map((c) => (
              <li key={c.id}>
                <span className="kbot-ai-connect__criterion">{c.label}</span>
                <span className="kbot-ai-connect__criterion-text">{c.text}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {refusal ? errorLine(refusal) : router ? (
          <>
            <p className="kbot-settings__card-copy">
              OpenRouter can check up to three free models after you sign in. {FREE_NOTICE}
            </p>
            <button type="button" className="kbot-settings__btn kbot-ai-connect__btn"
              data-testid="ai-connect-free" disabled={busy} onClick={() => void startFree()}>
              Try a free model with OpenRouter
            </button>
          </>
        ) : null}
        {errorLine(signin.error)}
        <div className="kbot-ai-connect__nav">
          {onSkip ? (
            <button
              type="button"
              className="kbot-settings__btn kbot-ai-connect__btn"
              data-testid="ai-connect-skip"
              onClick={skip}
            >
              Skip
            </button>
          ) : null}
          <button
            type="button"
            className={`kbot-settings__btn ${quietStart ? "kbot-ai-connect__btn" : "kbot-ai-connect__btn--primary"}`}
            data-testid="ai-connect-next"
            disabled={busy}
            onClick={() => go(2)}
          >
            Next
          </button>
        </div>
      </div>
    );
  }

  function providerScreen(): JSX.Element {
    if (!providersError && !providers) {
      return (
        <p className="kbot-settings__card-copy" role="status">
          Loading AI providers…
        </p>
      );
    }
    if (providersError || !provider) {
      return (
        <div className="kbot-ai-connect__screen">
          {errorLine(providersError ?? "Krellbot has no AI providers to offer.")}
          {startAt === 1 || cancelButton ? (
            <div className="kbot-ai-connect__nav">
              {startAt === 1 ? backButton(() => go(1)) : null}
              {cancelButton}
            </div>
          ) : null}
        </div>
      );
    }
    const keyOptional = provider.credential === "optional";
    const offersOpenRouter = provider.signin === "openrouter";
    const offersChatgpt = provider.signin === "chatgpt";
    const savedAccounts = offersChatgpt ? provider.chatgptAccounts : [];
    const providerLabel = `${ids}-provider-label`;
    return (
      <form
        className="kbot-settings__grid-form kbot-ai-connect__form"
        onSubmit={nextWithKey}
        data-testid="ai-connect-form"
        noValidate
      >
        <p className="kbot-settings__field-label" id={providerLabel}>
          Provider
        </p>
        <div
          role="radiogroup"
          aria-labelledby={providerLabel}
          className="kbot-ai-connect__choices kbot-ai-connect__choices--providers"
          data-testid="ai-connect-providers"
        >
          {groups.map((group) => {
            const tierId = group.tier ? `${ids}-tier-${group.tier.id}` : null;
            return (
              <div
                key={group.tier?.id ?? "ungrouped"}
                className="kbot-ai-connect__group"
                data-testid={`ai-connect-tier-${group.tier?.id ?? "other"}`}
              >
                {group.tier ? (
                  <div className="kbot-ai-connect__group-head" id={tierId ?? undefined}>
                    <p className="kbot-ai-connect__group-name">{group.tier.label}</p>
                    <p className="kbot-ai-connect__group-note">{group.tier.reason}</p>
                  </div>
                ) : null}
                {group.providers.map((p) => {
                  const nameId = `${ids}-provider-${p.id}`;
                  const lineId = `${ids}-provider-${p.id}-line`;
                  const line = guide?.oneLiners[p.id];
                  return (
                    <label key={p.id} className="kbot-ai-connect__choice">
                      <input
                        type="radio"
                        name={`${ids}-provider`}
                        value={p.id}
                        checked={p.id === provider.id}
                        onChange={() => chooseProvider(p.id)}
                        aria-labelledby={nameId}
                        aria-describedby={[line ? lineId : null, tierId].filter(Boolean).join(" ") || undefined}
                      />
                      <span className="kbot-ai-connect__choice-text">
                        <span className="kbot-ai-connect__choice-title" id={nameId}>
                          {p.label}
                        </span>
                        {line ? (
                          <span className="kbot-ai-connect__choice-detail" id={lineId}>
                            {line}
                          </span>
                        ) : null}
                      </span>
                    </label>
                  );
                })}
              </div>
            );
          })}
        </div>

        {provider.id === "anthropic" ? (
          <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-claude-note">
            {CLAUDE_NOTE}
          </p>
        ) : null}

        {provider.custom ? (
          <>
            <label className="kbot-settings__field-label" htmlFor={`${ids}-base-url`}>
              Base URL
            </label>
            <input
              id={`${ids}-base-url`}
              className="kbot-settings__input"
              type="url"
              autoComplete="off"
              spellCheck={false}
              value={baseUrl}
              onChange={(e) => changeBaseUrl(e.target.value)}
              aria-invalid={formError === BASE_URL_MISSING || undefined}
            />
            <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-base-url-hint">
              {LOOPBACK_HINT}
            </p>
          </>
        ) : null}

        <label className="kbot-settings__field-label" htmlFor={`${ids}-key`}>
          {keyOptional ? "API key (optional)" : "API key"}
        </label>
        <input
          id={`${ids}-key`}
          ref={keyInput}
          className="kbot-settings__input"
          type="password"
          autoComplete="off"
          spellCheck={false}
          aria-invalid={formError === KEY_MISSING || undefined}
        />
        {keyHeld ? (
          <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-key-held">
            {KEY_HELD}
          </p>
        ) : null}

        <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-egress-disclosure">
          {disclosureFor(provider, baseUrl)}
        </p>

        {offersOpenRouter ? (
          signin.unavailable.openrouter ? (
            <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-signin-unavailable">
              {signin.unavailable.openrouter}
            </p>
          ) : (
            <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-signin-note">
              {SIGNIN_NOTE}
            </p>
          )
        ) : null}
        {offersChatgpt ? (
          signin.unavailable.chatgpt ? (
            <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-signin-unavailable">
              {signin.unavailable.chatgpt}
            </p>
          ) : (
            <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-chatgpt-note">
              {CHATGPT_NOTE}
            </p>
          )
        ) : null}

        {errorLine(formError ?? signin.error)}

        <div className="kbot-ai-connect__nav">
          {startAt === 1 ? backButton(() => go(1)) : null}
          <button
            type="submit"
            className="kbot-settings__btn kbot-ai-connect__btn--primary"
            data-testid="ai-connect-next"
          >
            Next
          </button>
          {offersOpenRouter ? (
            <button
              type="button"
              className="kbot-settings__btn kbot-ai-connect__btn"
              onClick={() => nextWithSignin({ kind: "openrouter" })}
              disabled={signin.unavailable.openrouter !== undefined}
            >
              Sign in with OpenRouter
            </button>
          ) : null}
          {savedAccounts.map((account) => (
            <button
              key={account.id}
              type="button"
              className="kbot-settings__btn kbot-ai-connect__btn"
              data-oai-siwc-button=""
              onClick={() => nextWithSignin({ kind: "chatgpt", account: account.id })}
              disabled={signin.unavailable.chatgpt !== undefined}
            >
              {continueAsLabel(account, savedAccounts)}
            </button>
          ))}
          {offersChatgpt ? (
            <button
              type="button"
              className="kbot-settings__btn kbot-ai-connect__btn"
              data-oai-siwc-button=""
              onClick={() => nextWithSignin({ kind: "chatgpt" })}
              disabled={signin.unavailable.chatgpt !== undefined}
            >
              {savedAccounts.length > 0 ? "Use a different ChatGPT account" : "Continue with ChatGPT"}
            </button>
          ) : null}
          {cancelButton}
        </div>
      </form>
    );
  }

  function modelRows(group: ModelGroup, name: string): JSX.Element {
    const notesId = group.variant ? `${ids}-variant-${group.variant.id}` : undefined;
    return (
      <div
        key={group.variant?.id ?? "all"}
        className="kbot-ai-connect__group"
        data-testid={`ai-connect-variant-${group.variant?.id ?? "unclassified"}`}
      >
        {group.variant ? <VariantNotes id={notesId!} variant={group.variant} /> : null}
        {group.models.map((m) => {
          const titleId = `${ids}-model-${m.id}`;
          const context = contextLine(m);
          return (
            <label key={m.id} className="kbot-ai-connect__choice">
              <input
                type="radio"
                name={name}
                value={m.id}
                checked={model === m.id}
                onChange={() => setModel(m.id)}
                aria-labelledby={titleId}
                aria-describedby={notesId}
              />
              <span className="kbot-ai-connect__choice-text">
                <span className="kbot-ai-connect__choice-title" id={titleId}>
                  {m.displayName ?? m.id}
                </span>
                {m.displayName && m.displayName !== m.id ? (
                  <span className="kbot-ai-connect__choice-id">{m.id}</span>
                ) : null}
                {group.variant || context ? (
                  <span className="kbot-ai-connect__choice-detail">
                    {[
                      group.variant
                        ? `${group.variant.label} · Speed: ${group.variant.speed} · Cost: ${group.variant.cost}`
                        : null,
                      context,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                ) : null}
              </span>
            </label>
          );
        })}
      </div>
    );
  }

  function typedModel(reason: string): JSX.Element {
    return (
      <>
        <label className="kbot-settings__field-label" htmlFor={`${ids}-model-id`}>
          Model ID
        </label>
        <input
          id={`${ids}-model-id`}
          className="kbot-settings__input"
          type="text"
          autoComplete="off"
          spellCheck={false}
          value={model}
          onChange={(e) => setModel(e.target.value)}
          data-testid="ai-connect-model-id"
        />
        <p className="kbot-settings__card-copy kbot-settings__help" data-testid="ai-connect-model-reason">
          {reason}
        </p>
      </>
    );
  }

  function modelScreen(): JSX.Element {
    let body: ReactNode;
    if (method.kind !== "key") {
      body = typedModel(
        `Krellbot can list ${provider?.label ?? "the provider"}'s models only with an API key. To sign in instead, enter the model ID you want.`,
      );
    } else if (listing.status === "loading" || listing.status === "idle") {
      body = (
        <p className="kbot-settings__card-copy" role="status" data-testid="ai-connect-models-loading">
          Getting the models from {provider?.label ?? "the provider"}…
        </p>
      );
    } else if (listing.status === "failed") {
      body = (
        <>
          {errorLine(listing.message)}
          <div className="kbot-ai-connect__inline">
            <button
              type="button"
              className="kbot-settings__btn kbot-ai-connect__btn"
              onClick={() => provider && void loadModels(provider)}
            >
              Try again
            </button>
          </div>
          {typedModel(LIST_FAILED_REASON)}
        </>
      );
    } else if (listing.listing.listed && listing.listing.models.length === 0) {
      body = (
        <>
          <p className="kbot-settings__card-copy" role="status" data-testid="ai-connect-models-empty">
            {provider?.label ?? "The provider"} listed no chat models.
          </p>
          {typedModel(LIST_FAILED_REASON)}
        </>
      );
    } else if (!listing.listing.listed) {
      const reason = listing.listing.reason ?? "";
      body = typedModel(NO_LIST_REASONS[reason] ?? NO_LIST_FALLBACK);
    } else {
      body = modelList(listing.listing.models);
    }
    return (
      <form
        className="kbot-settings__grid-form kbot-ai-connect__form"
        onSubmit={nextToTest}
        data-testid="ai-connect-model-form"
        noValidate
      >
        {body}
        <div className="kbot-ai-connect__nav">
          {backButton(() => go(2))}
          <button
            type="submit"
            className="kbot-settings__btn kbot-ai-connect__btn--primary"
            data-testid="ai-connect-next"
            disabled={!model.trim()}
          >
            Next
          </button>
          {cancelButton}
        </div>
      </form>
    );
  }

  function modelList(models: AiModelInfo[]): ReactNode {
    const shown = filterModels(models, query);
    const sections = sectionModels(shown, guide);
    const name = `${ids}-model`;
    const groupLabel = `${ids}-models-label`;
    const sectionBlock = (key: string, label: string, list: ModelGroup[]): ReactNode =>
      list.length > 0 ? (
        <div className="kbot-ai-connect__section" data-testid={`ai-connect-${key}`}>
          <p className="kbot-ai-connect__section-name">{label}</p>
          {list.map((group) => modelRows(group, name))}
        </div>
      ) : null;
    return (
      <>
        <label className="kbot-settings__field-label" htmlFor={`${ids}-search`}>
          Search models
        </label>
        <input
          id={`${ids}-search`}
          className="kbot-settings__input"
          type="search"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          data-testid="ai-connect-model-search"
        />
        <p className="kbot-settings__field-label" id={groupLabel}>
          Model
        </p>
        <div
          role="radiogroup"
          aria-labelledby={groupLabel}
          className="kbot-ai-connect__choices kbot-ai-connect__choices--models"
          data-testid="ai-connect-models"
        >
          {shown.length === 0 ? (
            <p className="kbot-settings__card-copy" role="status">
              No models match “{query.trim()}”.
            </p>
          ) : null}
          {sectionBlock("recommended", RECOMMENDED_LABEL, sections.recommended)}
          {sectionBlock("other", sections.recommended.length > 0 ? OTHER_LABEL : ALL_LABEL, sections.other)}
        </div>
      </>
    );
  }

  function signinLabel(): string {
    if (method.kind === "openrouter") return "Sign in with OpenRouter";
    if (method.kind === "chatgpt" && method.account && provider) {
      const account = provider.chatgptAccounts.find((a) => a.id === method.account);
      if (account) return continueAsLabel(account, provider.chatgptAccounts);
    }
    return "Continue with ChatGPT";
  }

  function testScreen(): JSX.Element {
    if (welcome) {
      return (
        <div className="kbot-ai-connect__screen">
          <ChatgptWelcome titleId={`${ids}-welcome-title`} onGotIt={() => void gotIt()} />
        </div>
      );
    }
    const viaSignin = method.kind !== "key";
    const kind = method.kind === "openrouter" ? "openrouter" : "chatgpt";
    const unavailable = viaSignin ? signin.unavailable[kind] : undefined;
    const checked = test.status === "checked" ? test : null;
    const ready = test.status === "ready" ? test : null;
    const canFinish = checked !== null && (free ? checked.probe.capability === "tools" : isUsable(checked.probe.capability));
    const canRetest =
      checked !== null && (checked.probe.capability === "failed" || checked.probe.capability === "unprobed");
    const request = signinRequest();
    return (
      <div className="kbot-ai-connect__screen" data-testid="ai-connect-test">
        {test.status === "running" ? (
          <p className="kbot-settings__card-copy" role="status" data-testid="ai-connect-testing">
            Testing {model.trim()}…
          </p>
        ) : null}
        {unavailable ? (
          <p className="kbot-settings__card-copy" data-testid="ai-signin-unavailable">
            {unavailable}
          </p>
        ) : null}
        {signin.flow ? (
          <SigninWaiting
            kind={signin.flow.kind}
            authorizeUrl={signin.flow.authorizeUrl}
            onStop={signin.busy ? undefined : () => void signin.stopWaiting()}
          />
        ) : null}
        {test.status === "refused" ? errorLine(test.message) : null}
        {errorLine(signin.error)}
        {planNote ? (
          <p className="kbot-settings__card-copy" role="status" data-testid="ai-chatgpt-plan-disabled">
            {planNote}
          </p>
        ) : null}
        {checked ? (
          <CheckResult capability={checked.probe.capability} message={checked.probe.message} active={false} />
        ) : null}
        {ready ? <CheckResult capability={ready.connection.capability} message="" active /> : null}
        {checked && free ? (
          <p className="kbot-settings__card-copy">
            {checked.connection.model} on OpenRouter. Listed providers include{" "}
            {free.find((m) => m.id === checked.connection.model)?.providers.join(", ")}. {FREE_NOTICE}
            {checked.probe.error === "provider_data_policy_refused" ? (
              <a href="https://openrouter.ai/settings/privacy" target="_blank" rel="noreferrer">Review OpenRouter privacy settings</a>
            ) : null}
          </p>
        ) : null}
        {checked && !canFinish && !free ? (
          <p className="kbot-settings__card-copy" data-testid="ai-connect-fix-hint">
            Go back to change the model, or further back to change the key.
          </p>
        ) : null}
        {ready ? null : (
          <div className="kbot-ai-connect__nav">
            {backButton(() => void backFromTest(), busy)}
            {canFinish ? (
              <button
                type="button"
                className="kbot-settings__btn kbot-ai-connect__btn--primary"
                data-testid="ai-connect-finish"
                onClick={() => void finish()}
                disabled={busy}
              >
                {busy ? "Finishing…" : "Finish"}
              </button>
            ) : null}
            {canRetest && !viaSignin ? (
              <button
                type="button"
                className="kbot-settings__btn kbot-ai-connect__btn"
                onClick={() => void testAgain()}
                disabled={busy}
              >
                Test again
              </button>
            ) : null}
            {viaSignin && method.kind === "chatgpt" && signin.retryRegistration ? (
              <button
                type="button"
                className="kbot-settings__btn kbot-ai-connect__btn"
                data-oai-siwc-button=""
                onClick={() => void startSignin({ kind: "chatgpt", model: model.trim(), retry: true })}
                disabled={working || unavailable !== undefined}
              >
                Try again
              </button>
            ) : null}
            {viaSignin && request && !free ? (
              <button
                type="button"
                className="kbot-settings__btn kbot-ai-connect__btn"
                data-oai-siwc-button={kind === "chatgpt" ? "" : undefined}
                onClick={() => void startSignin(request)}
                disabled={working || unavailable !== undefined}
              >
                {signinLabel()}
              </button>
            ) : null}
            {cancelButton}
          </div>
        )}
      </div>
    );
  }

  const screen =
    step === 1 ? introScreen() : step === 2 ? providerScreen() : step === 3 ? modelScreen() : testScreen();

  return (
    <div className="kbot-ai-connect" data-testid="ai-connect-wizard" data-step={step}>
      <p className="kbot-ai-connect__progress" data-testid="ai-connect-progress">
        Step {step} of {STEP_COUNT}
      </p>
      <Heading
        ref={titleRef}
        tabIndex={-1}
        id={`${ids}-title`}
        className="kbot-ai-connect__title"
        data-testid="ai-connect-title"
      >
        {TITLES[step]}
      </Heading>
      {EXPLAIN[step] ? <p className="kbot-ai-connect__explain">{EXPLAIN[step]}</p> : null}
      {leftNotice && step === 3 ? (
        <p className="kbot-settings__card-copy" role="status" data-testid="ai-connect-left-notice">
          {leftNotice}
        </p>
      ) : null}
      {removeError ? (
        <p className="kbot-settings__error" role="alert" data-testid="ai-connect-remove-error">
          Krellbot could not remove the connection this setup made: {removeError}
        </p>
      ) : null}
      <div className="kbot-ai-connect__body" key={step}>
        {screen}
      </div>
    </div>
  );
}

function VariantNotes(props: { id: string; variant: AiGuideVariant }): JSX.Element {
  const { id, variant } = props;
  return (
    <div className="kbot-ai-connect__group-head" id={id}>
      <p className="kbot-ai-connect__group-name">{variant.label}</p>
      <p className="kbot-ai-connect__group-note">
        <span className="kbot-ai-connect__note-label">Strengths:</span> {variant.strengths}
      </p>
      <p className="kbot-ai-connect__group-note">
        <span className="kbot-ai-connect__note-label">Trade-offs:</span> {variant.tradeoffs}
      </p>
      <p className="kbot-ai-connect__group-note">
        <span className="kbot-ai-connect__note-label">Speed:</span> {variant.speed}
        {" · "}
        <span className="kbot-ai-connect__note-label">Cost:</span> {variant.cost}
      </p>
    </div>
  );
}
