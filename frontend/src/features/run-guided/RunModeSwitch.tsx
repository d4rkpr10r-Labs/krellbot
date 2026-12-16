/**
 * The Run page head's Guided | Advanced switch (M39.12).
 * Contract: KRELL-SIGNAL-20261010.
 *
 * Two pressed-state buttons in one group. While the default is still being
 * read, neither is pressed; a press is always the person's choice.
 */
import type { JSX } from "react";
import type { RunMode } from "./runModePersistence";
import "./RunGuided.signal.css";

const MODES: ReadonlyArray<{ mode: RunMode; label: string }> = [
  { mode: "guided", label: "Guided" },
  { mode: "advanced", label: "Advanced" },
];

export type RunModeSwitchProps = {
  mode: RunMode | null;
  onChange(mode: RunMode): void;
};

export function RunModeSwitch({ mode, onChange }: RunModeSwitchProps): JSX.Element {
  return (
    <div className="kbot-run-mode" role="group" aria-label="Run mode" data-testid="run-mode-switch">
      {MODES.map((item) => (
        <button
          key={item.mode}
          type="button"
          className="kbot-run-mode__option"
          title={item.mode === "guided"
            ? "Set up a crypto paper run step by step or follow a running strategy"
            : "See paper balances, controls, simulated fills and the offline rehearsal"}
          aria-pressed={mode === item.mode}
          data-testid={`run-mode-${item.mode}`}
          onClick={() => onChange(item.mode)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
