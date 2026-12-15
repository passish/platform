<script lang="ts">
  import { tick } from "svelte";
  import type { MissionError, MissionView, Verb } from "./client";
  import { terminalStates } from "./client";
  import { describe, label, utc } from "./format";
  import type { MissionStore, Outcome } from "./store.svelte";
  let { store, view }: { store: MissionStore; view: MissionView } = $props();

  const snapshot = $derived(view.mission.state);
  const plan = $derived(view.mission.plans.at(-1));
  const planActions = $derived(
    [...new Set((plan?.tasks ?? []).flatMap((task) => task.actions))].sort(),
  );
  const uncertain = $derived(
    view.assignments.filter((a) => a.status === "uncertain").length,
  );
  const terminal = $derived(terminalStates.includes(snapshot.state));

  // Inputs survive failures, stale reads and conflicts; only success clears them.
  let cancelDetail = $state("");
  let denyDetail = $state("");
  let permitted = $state<string[] | null>(null);
  const chosen = $derived(permitted ?? planActions);
  const inAnHour = () => {
    const at = Math.floor((Date.now() + 3600_000) / 60_000) * 60_000;
    const offset = new Date(at).getTimezoneOffset() * 60_000;
    return new Date(at - offset).toISOString().slice(0, 16);
  };
  let expires = $state(inAnHour());
  let errors = $state<Record<string, MissionError | undefined>>({});
  let notes = $state<Record<string, string>>({});

  function inputFor(verb: Verb | "reconcile") {
    const base = { expected_revision: snapshot.revision };
    if (verb === "cancel") return { ...base, detail: cancelDetail };
    if (verb === "deny") return { ...base, detail: denyDetail };
    if (verb === "approve")
      return {
        ...base,
        plan_revision: plan?.revision ?? 0,
        permitted_actions: [...chosen],
        expires_at: utc(expires),
      };
    return base;
  }
  const action = (verb: string) => `${verb}:${view.mission.mission_id}`;
  const retrying = (verb: Verb | "reconcile") =>
    errors[verb]?.ambiguous === true &&
    store.retrying(action(verb), inputFor(verb));

  async function run(verb: Verb | "reconcile") {
    const revision = snapshot.revision;
    const epoch = store.scopeEpoch;
    const mission = view.mission.mission_id;
    const outcome: Outcome =
      verb === "reconcile"
        ? await store.reconcile(revision)
        : await store.command(verb, inputFor(verb));
    if (outcome.status === "discarded") return;
    if (epoch !== store.scopeEpoch || mission !== store.missionId) return;
    errors = {
      ...errors,
      [verb]: outcome.status === "error" ? outcome.error : undefined,
    };
    if (outcome.status === "error" && outcome.error.code === "stale_revision") {
      notes = {
        ...notes,
        [verb]: `Mission is now at revision ${store.view?.mission.state.revision ?? "unknown"}. Review it and submit again to act on the current state.`,
      };
    } else notes = { ...notes, [verb]: "" };
    if (outcome.status === "done") {
      if (verb === "cancel") cancelDetail = "";
      if (verb === "deny") denyDetail = "";
      if (verb === "approve") permitted = null;
    }
    await tick();
    document
      .getElementById(
        outcome.status === "error" ? `control-${verb}-error` : "mission-title",
      )
      ?.focus();
  }
</script>

{#snippet feedback(verb: Verb | "reconcile")}
  {#if errors[verb]}
    <div
      id={`control-${verb}-error`}
      class="registry-error"
      role="alert"
      tabindex="-1"
    >
      <p>{describe(errors[verb]!)}</p>
      {#if errors[verb]!.reason === "recovery_target_unconfigured"}
        <p>
          Reconciliation is unavailable: no recovery target is configured for
          this deployment. Nothing was reserved or contacted.
        </p>
      {/if}
      {#if notes[verb]}<p>{notes[verb]}</p>{/if}
      {#if retrying(verb)}
        <p>
          Submitting the same input again reuses the same request key, so the
          server replays a recorded outcome instead of repeating the change.
        </p>
      {/if}
    </div>
  {/if}
{/snippet}

<section class="registry-section" aria-labelledby="controls-title">
  <h4 id="controls-title">Mission controls</h4>
  {#if !store.canWrite}
    <p>
      Read-only access. Owners pause, resume, cancel, approve, deny and
      reconcile; the server enforces this for every request.
    </p>
  {:else if terminal}
    <p>This mission is {label(snapshot.state)}. No further commands apply.</p>
  {:else}
    <p class="muted">
      Commands carry mission revision {snapshot.revision}. Cancelling stops this
      mission only and leaves its policy unchanged. Policy controls are in
      Administration: suspending a policy stops new occurrences and leaves
      existing missions unchanged, while revoking it cancels missions that no
      remaining origin authorizes.
    </p>
    {#if snapshot.state === "awaiting_approval"}
      <form
        class="registry-form"
        aria-labelledby="approve-title"
        onsubmit={(event) => {
          event.preventDefault();
          void run("approve");
        }}
      >
        <h5 id="approve-title">
          Approval decision for plan revision {plan?.revision}
        </h5>
        <fieldset>
          <legend>Permitted actions</legend>
          {#if planActions.length === 0}<p>
              This plan requests no actions.
            </p>{/if}
          {#each planActions as item (item)}
            <label class="check">
              <input
                type="checkbox"
                checked={chosen.includes(item)}
                onchange={(event) =>
                  (permitted = event.currentTarget.checked
                    ? [...chosen, item]
                    : chosen.filter((value) => value !== item))}
              />
              {item}
            </label>
          {/each}
        </fieldset>
        <label for="approve-expires">Approval expires (your local time)</label>
        <input
          id="approve-expires"
          class="input"
          type="datetime-local"
          bind:value={expires}
          required
        />
        <button
          class="btn preset-filled-primary-700-300"
          disabled={!!store.pending || !utc(expires)}
          >{retrying("approve")
            ? "Retry same approval"
            : "Approve plan"}</button
        >
        {@render feedback("approve")}
      </form>
      <form
        class="registry-form"
        aria-labelledby="deny-title"
        onsubmit={(event) => {
          event.preventDefault();
          void run("deny");
        }}
      >
        <h5 id="deny-title">Deny plan</h5>
        <label for="deny-detail">Reason recorded with the denial</label>
        <input
          id="deny-detail"
          class="input"
          maxlength="200"
          bind:value={denyDetail}
        />
        <p class="muted">Denial enters cancellation for this mission.</p>
        <button class="btn preset-tonal-error" disabled={!!store.pending}
          >{retrying("deny") ? "Retry same denial" : "Deny plan"}</button
        >
        {@render feedback("deny")}
      </form>
    {/if}
    <div class="registry-actions">
      {#if snapshot.state === "running"}
        <button
          class="btn preset-tonal-primary"
          disabled={!!store.pending}
          onclick={() => run("pause")}
          >{retrying("pause") ? "Retry same pause" : "Pause mission"}</button
        >
      {/if}
      {#if snapshot.state === "paused" || snapshot.state === "blocked"}
        <button
          class="btn preset-tonal-primary"
          disabled={!!store.pending}
          onclick={() => run("resume")}
          >{retrying("resume") ? "Retry same resume" : "Resume mission"}</button
        >
      {/if}
      {#if uncertain > 0 || snapshot.state === "recovering"}
        <button
          class="btn preset-tonal-primary"
          disabled={!!store.pending}
          onclick={() => run("reconcile")}
          >{retrying("reconcile")
            ? "Retry same reconciliation"
            : `Reconcile ${uncertain} uncertain assignment${uncertain === 1 ? "" : "s"}`}</button
        >
      {/if}
    </div>
    {@render feedback("pause")}
    {@render feedback("resume")}
    {@render feedback("reconcile")}
    {#if uncertain > 0 || snapshot.state === "recovering"}
      <p class="muted">
        Reconciliation asks the configured target and settles from its evidence.
        You cannot supply an outcome.
      </p>
    {/if}
    {#if snapshot.state !== "cancelling"}
      <form
        class="registry-form"
        aria-labelledby="cancel-title"
        onsubmit={(event) => {
          event.preventDefault();
          void run("cancel");
        }}
      >
        <h5 id="cancel-title">Cancel this mission</h5>
        <label for="cancel-detail">Reason recorded as an operator request</label
        >
        <input
          id="cancel-detail"
          class="input"
          maxlength="200"
          bind:value={cancelDetail}
        />
        <p class="muted">
          Stops this mission's work. Unsettled effects must be reconciled before
          cancellation can finish. Any policy stays unchanged.
        </p>
        <button class="btn preset-tonal-error" disabled={!!store.pending}
          >{retrying("cancel")
            ? "Retry same cancellation"
            : "Cancel mission"}</button
        >
        {@render feedback("cancel")}
      </form>
    {/if}
    {#if store.pending}<p role="status">
        Sending {label(store.pending.split(":")[0])}…
      </p>{/if}
  {/if}
</section>
