<script lang="ts">
  import { tick } from "svelte";
  import type { MissionError } from "./client";
  import { amounts, describe, label } from "./format";
  import type { MissionStore } from "./store.svelte";
  let { store }: { store: MissionStore } = $props();

  // Form input is local and survives failures; a scope change remounts it.
  let form = $state({
    objective: "",
    target_revision: "",
    environment_id: "",
    execution_profile: "browser-default",
    evidence: "",
    actions: "",
    capabilities: "browser",
    kind: "regression",
    priority: "standard",
    worker_slots: 1,
    browser_slots: 1,
    budget_worker_slots: 3,
    budget_browser_slots: 3,
    max_plan_revisions: 3,
    max_tasks_per_plan: 4,
    max_total_tasks: 9,
    max_depth: 3,
    max_attempts_per_task: 3,
    max_recoveries: 2,
    max_approval_renewals: 1,
    max_elapsed_minutes: 60,
    fresh: false,
  });
  let error = $state<MissionError | null>(null);
  let lastAction = $state<"preview" | "create" | "">("");
  const list = (value: string) =>
    value
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
  const slots = (worker: number, browser: number) =>
    Object.fromEntries(
      [
        ["worker_slots", worker],
        ["browser_slots", browser],
      ].filter(([, amount]) => Number(amount) > 0),
    );
  const work = $derived({
    objective: form.objective,
    target_revision: form.target_revision,
    environment_id: form.environment_id,
    execution_profile: form.execution_profile,
    evidence: list(form.evidence),
    actions: list(form.actions),
    capabilities: list(form.capabilities),
    kind: form.kind,
    priority: form.priority,
    estimate: slots(form.worker_slots, form.browser_slots),
    mission_budget: slots(form.budget_worker_slots, form.budget_browser_slots),
    limits: {
      max_plan_revisions: form.max_plan_revisions,
      max_tasks_per_plan: form.max_tasks_per_plan,
      max_total_tasks: form.max_total_tasks,
      max_depth: form.max_depth,
      max_attempts_per_task: form.max_attempts_per_task,
      max_recoveries: form.max_recoveries,
      max_approval_renewals: form.max_approval_renewals,
      max_elapsed_us: Math.round(form.max_elapsed_minutes * 60_000_000),
    },
  });
  const fields: Record<string, string> = {
    "/work/objective": "mission-objective",
    "/work/target_revision": "mission-target",
    "/work/environment_id": "mission-environment",
    "/work/execution_profile": "mission-profile",
    "/work/evidence": "mission-evidence",
    "/work/actions": "mission-actions",
    "/work/capabilities": "mission-capabilities",
  };
  const invalid = $derived(
    new Set((error?.fields ?? []).map((f) => fields[f.path]).filter(Boolean)),
  );
  const retrying = $derived(
    error?.ambiguous === true &&
      lastAction !== "" &&
      store.retrying(lastAction, { work, fresh: form.fresh }),
  );
  // A preview describes exactly this input; any edit makes it outdated.
  let previewed = $state("");
  const current = $derived(JSON.stringify(work) + form.fresh);

  async function submit(kind: "preview" | "create") {
    const epoch = store.scopeEpoch;
    lastAction = kind;
    const snapshot = current;
    const outcome =
      kind === "preview"
        ? await store.runPreview(work, form.fresh)
        : await store.createMission(work, form.fresh);
    if (outcome.status === "discarded" || epoch !== store.scopeEpoch) return;
    error = outcome.status === "error" ? outcome.error : null;
    if (outcome.status === "done" && kind === "preview") previewed = snapshot;
    await tick();
    if (error) {
      const first = [...invalid][0];
      document.getElementById(first ?? "create-error")?.focus();
    } else
      document
        .getElementById(kind === "preview" ? "preview-result" : "mission-title")
        ?.focus();
  }
</script>

<section class="registry-section" aria-labelledby="create-title">
  <h3 id="create-title">Preview and create a mission</h3>
  {#if !store.canWrite}
    <p>
      Read-only access. Owners preview and create missions; the server enforces
      this for every request.
    </p>
  {:else}
    <form
      class="registry-form mission-form"
      aria-labelledby="create-title"
      onsubmit={(event) => {
        event.preventDefault();
        void submit("preview");
      }}
    >
      <label for="mission-objective">Objective</label>
      <input
        id="mission-objective"
        class="input"
        bind:value={form.objective}
        required
        maxlength="200"
        aria-invalid={invalid.has("mission-objective")}
      />
      <label for="mission-environment">Environment</label>
      <select
        id="mission-environment"
        class="select"
        value={form.environment_id}
        onchange={(event) => (form.environment_id = event.currentTarget.value)}
        required
        aria-invalid={invalid.has("mission-environment")}
      >
        <option value="">Select a recorded environment</option>
        {#each store.productStatus?.environments ?? [] as environment (environment.environment_id)}
          <option value={environment.environment_id}
            >{environment.environment_id} · revision {environment.target_revision}
            · {environment.ready ? "ready" : "not ready"}</option
          >
        {/each}
      </select>
      {#if (store.productStatus?.environments ?? []).length === 0}
        <p class="muted">
          No environment readiness is recorded for this product.
        </p>
      {/if}
      <label for="mission-target">Target revision</label>
      <input
        id="mission-target"
        class="input"
        bind:value={form.target_revision}
        required
        aria-invalid={invalid.has("mission-target")}
      />
      <label for="mission-profile">Execution profile</label>
      <input
        id="mission-profile"
        class="input"
        bind:value={form.execution_profile}
        required
        aria-invalid={invalid.has("mission-profile")}
      />
      <label for="mission-actions">Actions (comma separated)</label>
      <input
        id="mission-actions"
        class="input"
        bind:value={form.actions}
        aria-invalid={invalid.has("mission-actions")}
      />
      <label for="mission-evidence">Evidence (comma separated)</label>
      <input
        id="mission-evidence"
        class="input"
        bind:value={form.evidence}
        aria-invalid={invalid.has("mission-evidence")}
      />
      <label for="mission-capabilities">Capabilities (comma separated)</label>
      <input
        id="mission-capabilities"
        class="input"
        bind:value={form.capabilities}
        aria-invalid={invalid.has("mission-capabilities")}
      />
      <label for="mission-kind">Kind</label>
      <select
        id="mission-kind"
        class="select"
        value={form.kind}
        onchange={(event) => (form.kind = event.currentTarget.value)}
      >
        <option value="regression">Regression</option>
        <option value="exploration">Exploration</option>
      </select>
      <label for="mission-priority">Priority</label>
      <select
        id="mission-priority"
        class="select"
        value={form.priority}
        onchange={(event) => (form.priority = event.currentTarget.value)}
      >
        <option value="urgent">Urgent</option>
        <option value="standard">Standard</option>
        <option value="background">Background</option>
      </select>
      <details>
        <summary>Estimate, mission budget and limits</summary>
        <div class="number-grid">
          <label
            >Estimated worker slots <input
              class="input"
              type="number"
              min="0"
              bind:value={form.worker_slots}
            /></label
          >
          <label
            >Estimated browser slots <input
              class="input"
              type="number"
              min="0"
              bind:value={form.browser_slots}
            /></label
          >
          <label
            >Budget worker slots <input
              class="input"
              type="number"
              min="0"
              bind:value={form.budget_worker_slots}
            /></label
          >
          <label
            >Budget browser slots <input
              class="input"
              type="number"
              min="0"
              bind:value={form.budget_browser_slots}
            /></label
          >
          <label
            >Plan revisions <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_plan_revisions}
            /></label
          >
          <label
            >Tasks per plan <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_tasks_per_plan}
            /></label
          >
          <label
            >Total tasks <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_total_tasks}
            /></label
          >
          <label
            >Depth <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_depth}
            /></label
          >
          <label
            >Attempts per task <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_attempts_per_task}
            /></label
          >
          <label
            >Recoveries <input
              class="input"
              type="number"
              min="0"
              bind:value={form.max_recoveries}
            /></label
          >
          <label
            >Approval renewals <input
              class="input"
              type="number"
              min="0"
              bind:value={form.max_approval_renewals}
            /></label
          >
          <label
            >Elapsed minutes <input
              class="input"
              type="number"
              min="1"
              bind:value={form.max_elapsed_minutes}
            /></label
          >
        </div>
      </details>
      <label class="check"
        ><input type="checkbox" bind:checked={form.fresh} /> Require fresh work (do
        not coalesce)</label
      >
      <div class="registry-actions">
        <button class="btn preset-tonal-primary" disabled={!!store.pending}
          >{retrying && lastAction === "preview"
            ? "Retry same preview"
            : "Preview (dry run)"}</button
        >
        <button
          type="button"
          class="btn preset-filled-primary-700-300"
          disabled={!!store.pending || previewed !== current}
          onclick={() => submit("create")}
          >{retrying && lastAction === "create"
            ? "Retry same creation"
            : "Create mission"}</button
        >
      </div>
      <p class="muted">
        Preview admits, reserves and dispatches nothing and contacts no target.
        Create is enabled after previewing this exact input.
      </p>
      {#if error}
        <div
          id="create-error"
          class="registry-error"
          role="alert"
          tabindex="-1"
        >
          <p>{describe(error)}</p>
          {#each error.fields as field (field.path)}
            <p>{field.path}: {label(field.reason)}</p>
          {/each}
          {#if retrying}
            <p>
              Submitting this unchanged input reuses its request key, so a
              mission created by the lost attempt is replayed, not duplicated.
            </p>
          {/if}
        </div>
      {/if}
    </form>
    {#if store.preview}
      <section
        id="preview-result"
        tabindex="-1"
        aria-labelledby="preview-title"
        class="registry-list"
      >
        <h4 id="preview-title">Preview result (nothing admitted)</h4>
        <p>
          Outcome: <strong>{label(store.preview.outcome)}</strong>{store.preview
            .reason
            ? ` · ${label(store.preview.reason)}`
            : ""}
        </p>
        <p>Estimate: {amounts(store.preview.estimate)}</p>
        {#if store.preview.coalesce_with}<p>
            Would coalesce with mission {store.preview.coalesce_with}.
          </p>{/if}
        {#if store.preview.blocked.length}
          <p>Prerequisites a claim would still need:</p>
          <ul>
            {#each store.preview.blocked as item (item)}<li>
                {label(item)}
              </li>{/each}
          </ul>
        {:else}
          <p>No blocked prerequisites were reported.</p>
        {/if}
        {#if previewed !== current}<p class="muted">
            The form changed after this preview. Preview again before creating.
          </p>{/if}
      </section>
    {/if}
    {#if store.admission}
      <p role="status">
        Last admission: {label(store.admission.outcome)}{store.admission.reason
          ? ` (${label(store.admission.reason)})`
          : ""}{store.admission.mission ? "" : ". No mission was created."}
      </p>
    {/if}
  {/if}
</section>
