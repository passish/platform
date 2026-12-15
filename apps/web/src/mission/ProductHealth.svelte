<script lang="ts">
  import AccountTable from "./AccountTable.svelte";
  import { describe, label } from "./format";
  import type { MissionStore } from "./store.svelte";
  let { store }: { store: MissionStore } = $props();
  const status = $derived(store.productStatus);
  const untracked = $derived(
    status?.unavailable.includes("worker_liveness_untracked") ?? false,
  );
  // A product-restricted reader is not shown organization aggregates (ADR 0028).
  const withheld = $derived(
    status?.unavailable.includes("organization_budget_restricted") ?? false,
  );
</script>

<section
  class="registry-section"
  aria-labelledby="health-title"
  aria-busy={store.status.status === "loading"}
>
  <h3 id="health-title">Workers, environments and budgets</h3>
  <button
    class="btn preset-tonal-primary"
    disabled={store.status.status === "loading"}
    onclick={() => store.loadStatus()}>Read current status</button
  >
  {#if store.status.status === "loading"}<p role="status">
      Loading product status…
    </p>
  {:else if store.errors.status}<p class="registry-error" role="alert">
      {describe(store.errors.status)}
    </p>
  {/if}
  {#if status}
    {#if status.unavailable.length}
      <p>
        Not available from this deployment: {status.unavailable
          .map(label)
          .join(", ")}.
      </p>
    {/if}
    <h4>Budgets</h4>
    {#each Object.entries(status.budget) as [level, account] (level)}
      {#if withheld && level === "organization"}
        <p>
          Organization budget: not shown, because your access is limited to
          selected products.
        </p>
      {:else}
        <AccountTable {account} caption={`${label(level)} budget`} />
      {/if}
    {/each}
    <h4>Workers</h4>
    {#if status.workers.length === 0}
      <p>No workers are registered for this product.</p>
    {:else}
      <div class="table-scroll">
        <table class="mission-table">
          <caption>Registered workers</caption>
          <thead>
            <tr>
              <th scope="col">Worker</th>
              <th scope="col">Enabled</th>
              <th scope="col">Liveness</th>
              <th scope="col">Capabilities</th>
            </tr>
          </thead>
          <tbody>
            {#each status.workers as worker (worker.worker_id)}
              <tr>
                <th scope="row">{worker.worker_id}</th>
                <td>{worker.enabled ? "yes" : "no"}</td>
                <td>
                  {worker.liveness === null
                    ? `unknown${untracked ? " (not tracked)" : ""}`
                    : label(worker.liveness)}
                </td>
                <td>{worker.capabilities.join(", ") || "none"}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
    <h4>Environment readiness</h4>
    {#if status.environments.length === 0}
      <p>No environment readiness is recorded for this product.</p>
    {:else}
      <div class="table-scroll">
        <table class="mission-table">
          <caption>Recorded environment readiness</caption>
          <thead>
            <tr>
              <th scope="col">Environment</th>
              <th scope="col">Ready</th>
              <th scope="col">Target revision</th>
              <th scope="col">Fingerprint</th>
              <th scope="col">Valid until (UTC)</th>
            </tr>
          </thead>
          <tbody>
            {#each status.environments as environment (environment.environment_id)}
              <tr>
                <th scope="row">{environment.environment_id}</th>
                <td>{environment.ready ? "ready" : "not ready"}</td>
                <td>{environment.target_revision}</td>
                <td>{environment.fingerprint}</td>
                <td
                  ><time datetime={environment.valid_until}
                    >{environment.valid_until}</time
                  ></td
                >
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <p class="muted">
        Readiness is the recorded value; this view does not probe environments.
      </p>
    {/if}
  {/if}
</section>
