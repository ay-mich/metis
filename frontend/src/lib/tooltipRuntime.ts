let initialized = false;

/**
 * Progressive-enhancement runtime for native `interestfor` + `popover="hint"` toggletips.
 *
 * - Conditionally loads `interestfor` and `@oddbird/popover-polyfill` ONLY when native
 *   browser support is missing.
 * - Falls back `popover="hint"` toggletips to `popover="auto"` in `beforetoggle` on
 *   browsers that lack `hint` support so click-opened tooltips still light-dismiss.
 * - Syncs `aria-expanded` on `[interestfor]` triggers via a single capturing `toggle`
 *   listener on `document` (`toggle` does not bubble).
 */
export function initTooltipRuntime(): void {
  if (initialized || typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  initialized = true;

  // 1. Sync aria-expanded from popover toggle events (capture phase — toggle does not bubble)
  document.addEventListener(
    "toggle",
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement) || !target.id) return;
      const newState = (event as ToggleEvent).newState;
      if (newState !== "open" && newState !== "closed") return;
      const expanded = newState === "open" ? "true" : "false";
      const triggers = document.querySelectorAll<HTMLElement>(
        `[interestfor="${CSS.escape(target.id)}"]`
      );
      for (const trigger of triggers) {
        if (trigger.hasAttribute("popovertarget")) {
          trigger.setAttribute("aria-expanded", expanded);
        }
      }
    },
    true
  );

  // 2. Fallback for browsers where popover="hint" is unsupported (defaults to "manual")
  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    const probe = document.createElement("div");
    probe.popover = "hint";
    if (probe.popover !== "hint") {
      document.addEventListener(
        "beforetoggle",
        (event) => {
          const target = event.target;
          if (!(target instanceof HTMLElement) || !target.id) return;
          const newState = (event as ToggleEvent).newState;
          if (newState !== "open") return;
          const isToggletip =
            target.getAttribute("popover") === "hint" &&
            document.querySelector(`[popovertarget="${CSS.escape(target.id)}"]`) !== null;
          if (isToggletip) {
            target.popover = "auto";
          }
        },
        true
      );
    }
  } else {
    // Conditionally polyfill Popover API only when native support is missing
    void import("@oddbird/popover-polyfill");
  }

  // 3. Conditionally polyfill Interest Invokers only when native support is missing
  if (!("interestForElement" in HTMLButtonElement.prototype)) {
    void import("interestfor");
  }
}
