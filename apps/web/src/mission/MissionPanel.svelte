<script lang="ts">
  import { tick, untrack } from "svelte";
  import { FocusMemory } from "../ui/focus";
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
    onlost,
  }: {
    client: MissionClient;
    organizationId: string;
    productId: string;
    canWrite: boolean;
    workspace: string;
    refreshMs?: number;
    /** Called once access to the product is lost, after mission state is erased. */
    onlost?: () => void;
  } = $props();

  let store = $state<MissionStore>();
  const focus = new FocusMemory();
  // A missing mission's detail is gone once its product's list is read again.
  // Focus that left with the detail goes to that list; other focus is kept.
  async function missionGone() {
    await tick();
    focus.restore(document.getElementById("missions-title"));
  }
  // A new principal (client) gets a new store; the old one is disposed and its
  // late callbacks are rejected by their generation.
  $effect(() => {
    const current = new MissionStore(
      client,
      () => onlost?.(),
      () => void missionGone(),
    );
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

<section
  class="scope-panel"
  aria-labelledby="mission-panel-title"
  onfocusin={focus.focusin}
  onfocusout={focus.focusout}
>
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
        <MissionQueue {store} />
        {#if store.missionId}
          <MissionDetail {store} />
        {:else}
          <p class="registry-section">
            Open a mission to see its plan, controls, budget, evidence, recovery
            and timeline.
          </p>
        {/if}
        <MissionCreate {store} />
      {:else if workspace === "operations"}
        <ProductHealth {store} />
      {:else if workspace === "administration"}
        <PolicyControls {store} />
      {/if}
    {/key}
  {/if}
</section>
