/**
 * The Krell tab (M38.16). With no usable model it shows only the connect
 * wizard (M39.11); once a usable model is active (connected here, or in
 * Settings and the tab shown again), it shows the shared conversation.
 * The wizard's Skip leaves Krell unconnected and changes nothing; the tab
 * then offers to open the wizard again. While the welcome shows, its Skip
 * (which also turns the welcome off) does that, and the wizard shows no Skip
 * of its own. Past the wizard's first screen the welcome folds away, so the
 * tab keeps one primary button and no Skip that could drop work in
 * progress; it returns on Back to the first screen, and after Finish.
 * Once the setup tour is done or skipped, the welcome stops offering it
 * and does not show (M40.8). While the tour is running, the welcome keeps
 * its words but trades Take the tour and Skip for "Tour in progress", and
 * the Tour button hides, so only one guide speaks at a time (M41.1).
 * Contract: KRELL-SIGNAL-20261010.
 */
import { useEffect, useId, useRef, useState, type JSX } from "react";
import { PageHeader } from "../../components/page/PageHeader";
import { useGuidedPrompts, writeGuidedPrompts } from "../onboarding/guidedPromptsPersistence";
import { ConnectWizard, type Step } from "../ai-connect/ConnectWizard";
import { KrellConversation } from "./KrellConversation";
import { useKrell } from "./KrellConversationProvider";
import "./krell.css";

/** Focus the Krell tab's composer, or the tab itself while it has none. */
export function focusKrellComposer(): void {
  const view = document.querySelector<HTMLElement>("[data-krell-view]");
  const target = view?.querySelector<HTMLElement>("[data-krell-composer]") ?? view;
  target?.focus();
}

/**
 * The first-visit welcome (M39.5): flat, no box, two buttons. Its Skip also
 * stands for the connect wizard's Skip below it (`onSkip`), so the tab never
 * shows two Skips.
 */
function KrellWelcome({
  onTakeTour,
  onSkip,
  tourActive = false,
}: {
  onTakeTour?: () => void;
  onSkip?: () => void;
  tourActive?: boolean;
}): JSX.Element {
  return (
    <div className="kbot-krell__welcome" data-testid="krell-welcome">
      <h2 className="kbot-krell__welcome-title">Welcome to Krellbot!</h2>
      <p className="kbot-krell__welcome-copy">
        There are a few ways to get started. Krell, our AI assistant, can help you below. Or take the guided
        tour. If you&apos;re all set, hit Skip and dive in on your own, with no more guided instructions.
      </p>
      {tourActive ? (
        <p className="kbot-krell__line" role="status" data-testid="krell-welcome-tour-in-progress">
          Tour in progress
        </p>
      ) : (
        <div className="kbot-krell__welcome-actions">
          {onTakeTour ? (
            <button type="button" className="kbot-krell__go" onClick={onTakeTour}>
              Take the tour
            </button>
          ) : null}
          <button
            type="button"
            className="kbot-krell__btn"
            onClick={() => {
              writeGuidedPrompts(false);
              onSkip?.();
            }}
          >
            Skip
          </button>
        </div>
      )}
    </div>
  );
}

export type KrellViewProps = {
  /** Opens the setup tour; the welcome and the Tour button offer it. */
  onTakeTour?: () => void;
  /**
   * The setup tour was done or skipped (M40.8). The welcome exists to offer
   * it, so it no longer shows; the connect wizard keeps its own Skip.
   */
  tourFinished?: boolean;
  /** The setup tour is open now: Krell's welcome does not offer it again (M41.1). */
  tourActive?: boolean;
};

export function KrellView({ onTakeTour, tourFinished = false, tourActive = false }: KrellViewProps = {}): JSX.Element {
  const krell = useKrell();
  const guided = useGuidedPrompts();
  const headingId = useId();
  const [confirmingClear, setConfirmingClear] = useState(false);
  // Skip on the wizard: no model, nothing changed, the wizard folded away until asked for.
  const [skipped, setSkipped] = useState(false);
  const [reopened, setReopened] = useState(false);
  // The connect wizard's screen, as it reports it.
  const [wizardStep, setWizardStep] = useState<Step>(1);
  const reopenRef = useRef<HTMLButtonElement>(null);
  const clearRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  /** Where focus goes when the clear question closes. */
  const afterConfirm = useRef<"clear" | "composer" | null>(null);
  const noModel = krell.status === "ready" && krell.connection === null;
  // The welcome shows until the first message; after it, only a small Tour button.
  const started = krell.messages.some((item) => item.kind === "user");
  // Past the wizard's first screen, the welcome steps aside.
  const wizardUnderway = noModel && !skipped && wizardStep > 1;
  const showWelcome = guided && !tourFinished && krell.status === "ready" && !started && !wizardUnderway;
  const showTourButton = guided && krell.status === "ready" && started && onTakeTour !== undefined && !tourActive;
  const canClear = krell.status === "ready" && !noModel;

  useEffect(() => {
    // Skip removes the button that had focus; the button that brings the wizard back takes it.
    if (skipped) reopenRef.current?.focus();
  }, [skipped]);

  useEffect(() => {
    // Opening the question focuses Cancel, the safe choice. Closing it puts
    // focus back on "Clear conversation", or on the composer after a clear.
    if (confirmingClear) {
      cancelRef.current?.focus();
      return;
    }
    if (afterConfirm.current === "clear") clearRef.current?.focus();
    if (afterConfirm.current === "composer") focusKrellComposer();
    afterConfirm.current = null;
  }, [confirmingClear]);

  return (
    <section
      className="kbot-krell kbot-krell--tab"
      data-testid="krell-view"
      data-krell-view=""
      tabIndex={-1}
      aria-labelledby={headingId}
    >
      <PageHeader
        title="Krell"
        titleId={headingId}
        subtitle={
          krell.status === "ready" && !started && !wizardUnderway && !skipped
            ? noModel
              ? "AI is optional. Connect a model to ask about crypto strategies or prediction markets."
              : "Ask about a crypto strategy, browse Kalshi or Polymarket, or check a paper run."
            : null
        }
        actions={
          showTourButton || canClear ? (
            <>
              {showTourButton ? (
                <button type="button" className="kbot-krell__btn" onClick={onTakeTour}>
                  Tour
                </button>
              ) : null}
              {canClear ? (
                confirmingClear ? (
                  <div
                    className="kbot-krell__confirm"
                    role="group"
                    aria-label="Clear the conversation"
                    onKeyDown={(event) => {
                      if (event.key !== "Escape" || event.altKey || event.ctrlKey ||
                          event.metaKey || event.shiftKey || event.nativeEvent.isComposing) return;
                      event.preventDefault();
                      event.stopPropagation();
                      afterConfirm.current = "clear";
                      setConfirmingClear(false);
                    }}
                  >
                    <p className="kbot-krell__line">Clear the conversation and any open cards?</p>
                    <button
                      type="button"
                      className="kbot-krell__btn kbot-krell__btn--danger"
                      disabled={krell.pending}
                      onClick={() => {
                        afterConfirm.current = "composer";
                        setConfirmingClear(false);
                        krell.clear();
                      }}
                    >
                      Yes, clear
                    </button>
                    <button
                      type="button"
                      ref={cancelRef}
                      className="kbot-krell__btn"
                      onClick={() => {
                        afterConfirm.current = "clear";
                        setConfirmingClear(false);
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    ref={clearRef}
                    className="kbot-krell__btn"
                    onClick={() => setConfirmingClear(true)}
                    disabled={krell.pending}
                  >
                    Clear conversation
                  </button>
                )
              ) : null}
            </>
          ) : null
        }
      />
      {showWelcome ? (
        <KrellWelcome onTakeTour={onTakeTour} onSkip={() => setSkipped(true)} tourActive={tourActive} />
      ) : null}
      {noModel && skipped ? (
        <div className="kbot-krell__connect" data-testid="krell-no-brain">
          <p className="kbot-krell__line">
            Connect an AI model to chat with Krell. You can try crypto strategies
            and browse Kalshi or Polymarket without an AI connection.
          </p>
          <div className="kbot-krell__welcome-actions">
            <button
              type="button"
              ref={reopenRef}
              className="kbot-krell__btn"
              onClick={() => {
                setReopened(true);
                setSkipped(false);
              }}
            >
              Connect your AI
            </button>
          </div>
        </div>
      ) : noModel ? (
        <ConnectWizard
          // Only Finish (the new connection now active) can make Krell ready; an earlier read would
          // still be running when Finish asks for the next one, and the provider folds the two together.
          onConnected={krell.reload}
          // With the welcome above, its Skip is the one Skip and its Take the tour the one primary.
          onSkip={showWelcome ? undefined : () => setSkipped(true)}
          quietStart={showWelcome}
          onStep={setWizardStep}
          focusOnShow={reopened}
        />
      ) : (
        <KrellConversation />
      )}
    </section>
  );
}
