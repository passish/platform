<script lang="ts">
  import { tick, untrack } from "svelte";
  import { FocusMemory } from "../ui/focus";
  import { RegistryClient } from "./client";
  import { RegistryStore } from "./store.svelte";
  import RecordList from "./RecordList.svelte";
  import { MissionClient } from "../mission/client";
  import MissionPanel from "../mission/MissionPanel.svelte";
  let {
    client,
    missionClient,
    workspace,
  }: {
    client?: RegistryClient;
    missionClient?: MissionClient;
    workspace: string;
  } = $props();
  // One principal: both clients share the in-memory token and are replaced together.
  let localClient = $state<RegistryClient>();
  let localMissionClient = $state<MissionClient>();
  const defaultClient = new RegistryClient();
  const defaultMissionClient = new MissionClient();
  const activeClient = $derived(localClient ?? client ?? defaultClient);
  const activeMissionClient = $derived(
    localMissionClient ?? missionClient ?? defaultMissionClient,
  );
  const missionWorkspace = $derived(
    ["execution", "operations", "administration"].includes(workspace),
  );
  let store = $state<RegistryStore>();
  const focus = new FocusMemory();
  /**
   * Lost mission scope erases the mission view and reads a fresh session, which
   * unmounts everything below the heading. Focus that went with it moves to the
   * organization selector, described by the access notice, once the session is
   * shown; focus the user moved elsewhere meanwhile is kept.
   */
  async function scopeLost(current: RegistryStore) {
    await current.scopeLost();
    await tick();
    if (store === current)
      focus.restore(
        document.getElementById("registry-organization"),
        document.getElementById("registry-title"),
      );
  }
  /**
   * A denied registry reload reads a fresh session, which removes the Refresh
   * registry button with the selection. Focus that went with it moves to
   * Refresh session; focus the user moved elsewhere is kept.
   */
  async function reload(current: RegistryStore) {
    await current.reload();
    await tick();
    if (store === current)
      focus.restore(document.getElementById("registry-refresh-session"));
  }
  let token = $state("");
  $effect(() => {
    const current = new RegistryStore(activeClient);
    store = current;
    untrack(() => {
      void current.connect();
    });
    return () => current.dispose();
  });
</script>

<section
  class="scope-panel"
  aria-labelledby="registry-title"
  aria-busy={store?.sessionStatus === "loading"}
  onfocusin={focus.focusin}
  onfocusout={focus.focusout}
>
  <h2 id="registry-title" tabindex="-1">Product registry</h2>
  {#if import.meta.env.DEV}
    <details>
      <summary>Local development session</summary>
      <p class="muted">
        Use an explicitly configured local identity. The token stays in memory
        and is cleared from this field on connect.
      </p>
      <form
        class="registry-form"
        onsubmit={(event) => {
          event.preventDefault();
          localClient = new RegistryClient(undefined, token);
          localMissionClient = new MissionClient(undefined, token);
          token = "";
        }}
      >
        <label for="local-token">Local bearer token</label>
        <input
          id="local-token"
          class="input"
          type="password"
          bind:value={token}
          autocomplete="off"
        />
        <button type="submit" class="btn preset-tonal-primary"
          >Connect local session</button
        >
        <button
          type="button"
          class="btn preset-tonal-surface"
          onclick={() => {
            token = "";
            localClient = new RegistryClient();
            localMissionClient = new MissionClient();
          }}>Clear local session</button
        >
      </form>
    </details>
  {/if}
  {#if store}
    <!-- Kept while the session is read so keyboard focus stays on the button (#78). -->
    <div class="registry-actions">
      <button
        id="registry-refresh-session"
        class="btn preset-tonal-primary"
        onclick={() => store?.refreshSession()}>Refresh session</button
      >
      {#if store.organizationId}<button
          class="btn preset-tonal-primary"
          onclick={() => store && void reload(store)}>Refresh registry</button
        >{/if}
    </div>
    <!-- One persistent live region, present before its text changes. -->
    <p id="registry-notice" role="status">{store.notice}</p>
  {/if}
  {#if !store || store.sessionStatus === "loading"}<p role="status">
      Loading session and organizations…
    </p>
  {:else}
    {#if store.error}<p role="alert" class="registry-error">
        {store.error.message}
      </p>{/if}
    {#if store.sessionStatus === "ready"}
      <div class="scope-controls">
        <label for="registry-organization"
          >Organization
          <select
            id="registry-organization"
            aria-describedby={store.notice ? "registry-notice" : undefined}
            value={store.organizationId}
            onchange={(event) =>
              store?.selectOrganization(event.currentTarget.value)}
          >
            <option value="">Select an organization</option>
            {#each store.organizations.items as organization (organization.organization_id)}<option
                value={organization.organization_id}
                >{organization.display_name}</option
              >{/each}
          </select>
        </label>
        <label for="registry-product"
          >Product
          <select
            id="registry-product"
            value={store.productId}
            disabled={!store.organizationId ||
              store.productsStatus !== "ready" ||
              store.products.items.length === 0}
            onchange={(event) =>
              store?.selectProduct(event.currentTarget.value)}
          >
            <option value="">Select a product</option>
            {#each store.products.items as product (product.product_id)}<option
                value={product.product_id}>{product.display_name}</option
              >{/each}
          </select>
        </label>
      </div>
      <p role="status">
        {store.organization?.display_name ?? "No organization selected"} · {store
          .product?.display_name ?? "No product selected"}
      </p>
      {#if store.productsStatus === "loading"}<p role="status">
          Loading products…
        </p>{/if}
      {#if store.detailsStatus === "loading"}<p role="status">
          Loading systems, environments and history…
        </p>{/if}
      {#key store.scopeEpoch}
        {#if workspace === "overview"}
          <RecordList kind="organizations" {store} />
          {#if store.organizationId && store.canRead}<RecordList
              kind="products"
              {store}
            />{/if}
          {#if store.productId}
            <RecordList kind="systems" {store} />
            <RecordList kind="environments" {store} />
            <p class="muted">
              Environments are registration metadata. Registration does not
              contact or provision any target.
            </p>
          {/if}
        {:else if workspace === "history"}
          <section aria-labelledby="history-title" class="registry-section">
            <h3 id="history-title">Registry history</h3>
            {#if !store.productId}<p>
                Select a product to inspect its history.
              </p>
            {:else if store.detailsStatus === "ready"}
              {#if store.history.items.length === 0}<p>
                  No registry history available for this product.
                </p>{/if}
              <ol class="registry-list">
                {#each store.history.items as event (event.event_id)}
                  <li>
                    <p>
                      <strong>{event.entity_kind} {event.payload.action}</strong
                      >
                      · revision {event.revision}
                    </p>
                    <p>
                      {event.payload.action === "registered"
                        ? `${event.payload.display_name} (${event.payload.key})`
                        : `${event.payload.old_display_name} → ${event.payload.new_display_name}`}
                    </p>
                    <p class="muted">
                      <time datetime={event.recorded_at}
                        >{event.recorded_at}</time
                      >
                      · {event.actor_id}
                    </p>
                    <p class="muted">
                      Entity {event.entity_id} · event {event.event_id}
                    </p>
                  </li>
                {/each}
              </ol>
              {#if store.history.next_cursor}<button
                  class="btn preset-tonal-primary"
                  disabled={store.morePending}
                  onclick={() => store?.more("history")}
                  >Load more history</button
                >{/if}
            {/if}
          </section>
        {:else if !missionWorkspace}<p class="muted">
            Registry context is shared across workspaces. Registration is in
            Overview; its timeline is in History.
          </p>{/if}
      {/key}
      {#if missionWorkspace}
        <MissionPanel
          client={activeMissionClient}
          organizationId={store.organizationId}
          productId={store.productId}
          canWrite={store.canWrite}
          {workspace}
          onlost={() => store && void scopeLost(store)}
        />
      {/if}
    {/if}
  {/if}
</section>
