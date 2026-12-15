<script lang="ts">
  import { untrack } from "svelte";
  import { MissionClient } from "./client";
  import { MissionStore } from "./store.svelte";
  import MissionCreate from "./MissionCreate.svelte";
  import MissionDetail from "./MissionDetail.svelte";
  import MissionQueue from "./MissionQueue.svelte";
  import PolicyControls from "./PolicyControls.svelte";
  import ProductHealth from "./ProductHealth.svelte";
  let {
    client,
    organizationId,
    productId,
    canWrite,
    workspace,
    refreshMs = 10_000,
  }: {
    client: MissionClient;
    organizationId: string;
    productId: string;
    canWrite: boolean;
    workspace: string;
    refreshMs?: number;
  } = $props();

  let store = $state<MissionStore>();
  // A new principal (client) gets a new store; the old one is disposed and its
  // late callbacks are rejected by their generation.
  $effect(() => {
    const current = new MissionStore(client);
    store = current;
    return () => current.dispose();
  });
  $effect(() => {
    const current = store,
      organization = organizationId,
      product = productId,
      write = canWrite;
    if (current)
      untrack(() => void current.setScope(organization, product, write));
  });
  let live = $state(false);
  $effect(() => {
    const current = store;
    if (!live || !current || !current.productId) return;
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const step = async () => {
      if (!current.pending) {
        await Promise.all([
          current.refreshMission(),
          current.loadQueue(),
          current.loadMissions(),
        ]);
      }
      if (!stopped) timer = setTimeout(step, refreshMs);
    };
    timer = setTimeout(step, refreshMs);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  });
</script>

<section class="scope-panel" aria-labelledby="mission-panel-title">
  <h2 id="mission-panel-title">
    {workspace === "operations"
      ? "Mission operations"
      : workspace === "administration"
        ? "Mission policies"
        : "Mission execution"}
  </h2>
  <p class="sr-only" role="status" aria-live="polite">{store?.announcement}</p>
  {#if !store || !organizationId || !productId}
    <p>
      Select an organization and product in Overview. Mission data is scoped to
      that product and erased when the selection changes.
    </p>
  {:else}
    {#if store.announcement}<p class="muted" aria-hidden="true">
        {store.announcement}
      </p>{/if}
    {#key store.scopeEpoch}
      {#if workspace === "execution"}
        <div class="registry-actions">
          <button
            class="btn preset-tonal-primary"
            onclick={() => store?.refreshProduct()}
            >Read current missions and queue</button
          >
          <label class="check"
            ><input type="checkbox" bind:checked={live} /> Refresh every {Math.round(
              refreshMs / 1000,
            )} seconds</label
          >
        </div>
        <div class="mission-columns">
          <div>
            <MissionQueue {store} />
            <MissionCreate {store} />
          </div>
          <div>
            {#if store.missionId}
              <MissionDetail {store} />
            {:else}
              <p class="registry-section">
                Open a mission to see its plan, controls, budget, evidence,
                recovery and timeline.
              </p>
            {/if}
          </div>
        </div>
      {:else if workspace === "operations"}
        <ProductHealth {store} />
      {:else if workspace === "administration"}
        <PolicyControls {store} />
      {/if}
    {/key}
  {/if}
</section>
