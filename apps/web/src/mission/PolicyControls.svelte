<script lang="ts">
  import { tick } from "svelte";
  import type { MissionError, PolicyControl, PolicyDto } from "./client";
  import { describe, label } from "./format";
  import type { MissionStore } from "./store.svelte";
  let { store }: { store: MissionStore } = $props();
  let errors = $state<Record<string, MissionError | undefined>>({});
  let notes = $state<Record<string, string>>({});
  let confirmRevoke = $state<Record<string, boolean>>({});
  const id = (policy: PolicyDto) =>
    `policy-${policy.policy_id.replace(/[^A-Za-z0-9_-]/g, "_")}`;
  const intent: Record<string, PolicyControl> = {};

  async function set(policy: PolicyDto, status: PolicyControl) {
    const epoch = store.scopeEpoch;
    intent[policy.policy_id] = status;
    const outcome = await store.setPolicyStatus(policy, status);
    if (outcome.status === "discarded" || epoch !== store.scopeEpoch) return;
    const shown = store.policies.find((p) => p.policy_id === policy.policy_id);
    errors = {
      ...errors,
      [policy.policy_id]:
        outcome.status === "error" ? outcome.error : undefined,
    };
    notes = {
      ...notes,
      [policy.policy_id]:
        outcome.status === "error" && outcome.error.code === "stale_revision"
          ? `The policy changed: it is now ${label(shown?.status)} at control version ${shown?.version}. Nothing was applied; decide again.`
          : "",
    };
    if (outcome.status === "done")
      confirmRevoke = { ...confirmRevoke, [policy.policy_id]: false };
    await tick();
    document
      .getElementById(
        outcome.status === "error" ? `${id(policy)}-error` : id(policy),
      )
      ?.focus();
  }
  const retrying = (policy: PolicyDto) => {
    const status = intent[policy.policy_id];
    return (
      errors[policy.policy_id]?.ambiguous === true &&
      status !== undefined &&
      store.retrying(`policy:${policy.policy_id}`, {
        expected_version: policy.version,
        status,
      })
    );
  };
</script>

<section
  class="registry-section"
  aria-labelledby="policies-title"
  aria-busy={store.status.policies === "loading"}
>
  <h3 id="policies-title">Policy status and controls</h3>
  <p>
    Policies are opt-in: a new policy is disabled until an owner enables it.
    <strong>Suspending a policy pauses it</strong>: no new occurrences are
    admitted, and its existing missions keep their state. Revoking is final and
    cancels only missions no remaining origin authorizes. To stop one mission,
    use Cancel mission in Execution; that leaves the policy unchanged.
  </p>
  <button
    class="btn preset-tonal-primary"
    disabled={store.status.policies === "loading"}
    onclick={() => store.loadPolicies()}>Read current policies</button
  >
  {#if store.status.policies === "loading"}<p role="status">
      Loading policies…
    </p>
  {:else if store.errors.policies}<p class="registry-error" role="alert">
      {describe(store.errors.policies)}
    </p>
  {:else if store.status.policies === "ready" && store.policies.length === 0}
    <p>No policies are defined for this product.</p>
  {/if}
  <ul class="registry-list">
    {#each store.policies as policy (policy.policy_id)}
      <li id={id(policy)} tabindex="-1">
        <p>
          <strong>{policy.policy_id}</strong> · {label(policy.status)}
        </p>
        <p class="muted">
          Grant revision {policy.revision} · control version {policy.version} · mode
          {label(String(policy.terms.mode ?? "unknown"))} · owner {policy.owner_id}
        </p>
        <p class="muted">
          Next evaluation: {policy.next_evaluation_at ?? "not scheduled"} · last admitted:
          {policy.last_admitted_at ?? "never"}
        </p>
        {#if store.canWrite && policy.status !== "revoked"}
          <div class="registry-actions">
            {#if policy.status === "disabled" || policy.status === "suspended"}
              <button
                class="btn preset-tonal-primary"
                disabled={!!store.pending}
                onclick={() => set(policy, "enabled")}
                >{retrying(policy)
                  ? "Retry same request"
                  : `Enable ${policy.policy_id}`}</button
              >
            {/if}
            {#if policy.status === "enabled"}
              <button
                class="btn preset-tonal-primary"
                disabled={!!store.pending}
                onclick={() => set(policy, "suspended")}
                >{retrying(policy)
                  ? "Retry same request"
                  : `Pause (suspend) ${policy.policy_id}`}</button
              >
            {/if}
          </div>
          <label class="check">
            <input
              type="checkbox"
              bind:checked={confirmRevoke[policy.policy_id]}
            />
            I understand revoking {policy.policy_id} is final
          </label>
          <button
            class="btn preset-tonal-error"
            disabled={!!store.pending || !confirmRevoke[policy.policy_id]}
            onclick={() => set(policy, "revoked")}
            >Revoke {policy.policy_id}</button
          >
        {:else if !store.canWrite}
          <p class="muted">Read-only access. Owners change policy status.</p>
        {/if}
        {#if errors[policy.policy_id]}
          <div
            id={`${id(policy)}-error`}
            class="registry-error"
            role="alert"
            tabindex="-1"
          >
            <p>{describe(errors[policy.policy_id]!)}</p>
            {#if notes[policy.policy_id]}<p>{notes[policy.policy_id]}</p>{/if}
            {#if retrying(policy)}
              <p>
                Repeating the same change reuses its request key and control
                version, so it replays instead of applying twice. Read the
                policy first if you are unsure.
              </p>
              <button
                class="btn preset-tonal-surface"
                onclick={() => store.refreshPolicy(policy.policy_id)}
                >Read {policy.policy_id}</button
              >
            {/if}
          </div>
        {/if}
      </li>
    {/each}
  </ul>
  {#if store.pending.startsWith("policy:")}<p role="status">
      Sending policy change…
    </p>{/if}
</section>
