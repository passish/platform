<script lang="ts">
  import { onMount, tick } from "svelte";
  import ThemeSwitch from "./ui/ThemeSwitch.svelte";
  import type { ScopeState } from "./scope";
  import { workspaces } from "./workspaces";
  import RegistryPanel from "./registry/RegistryPanel.svelte";
  import type { RegistryClient } from "./registry/client";
  import type { MissionClient } from "./mission/client";

  let {
    scope,
    registryClient,
    missionClient,
  }: {
    scope?: ScopeState;
    registryClient?: RegistryClient;
    missionClient?: MissionClient;
  } = $props();
  let organizationId = $state("");
  let productId = $state("");
  const organizations = $derived(
    scope?.status === "ready" ? scope.organizations : [],
  );
  const organization = $derived(
    organizations.find(({ id }) => id === organizationId),
  );
  const product = $derived(
    organization?.products.find(({ id }) => id === productId),
  );

  $effect(() => {
    if (!organization) organizationId = "";
    if (!product) productId = "";
  });

  let selected = $state<(typeof workspaces)[number]>(workspaces[0]);

  onMount(() => {
    const syncHash = async (event?: HashChangeEvent) => {
      if (window.location.hash === "#main") return;
      selected =
        workspaces.find(({ id }) => `#${id}` === window.location.hash) ??
        workspaces[0];
      if (event) {
        await tick();
        document.getElementById(selected.id)?.focus();
      }
    };
    syncHash();
    window.addEventListener("hashchange", syncHash);
    return () => window.removeEventListener("hashchange", syncHash);
  });
</script>

<a class="skip-link btn preset-filled-primary-700-300" href="#main"
  >Skip to content</a
>
<div class="shell">
  <header class="shell-header">
    <div>
      <p class="brand">Passish</p>
      <p class="muted">Software quality and product intelligence</p>
    </div>
    <ThemeSwitch />
  </header>
  <div class="shell-layout">
    <aside>
      <p class="workspace-label" id="workspace-navigation">Workspaces</p>
      <nav class="workspace-nav" aria-labelledby="workspace-navigation">
        {#each workspaces as workspace (workspace.id)}
          <a
            class={`btn workspace-link ${selected.id === workspace.id ? "preset-filled-primary-700-300" : "preset-tonal-surface"}`}
            href={`#${workspace.id}`}
            aria-current={selected.id === workspace.id ? "page" : undefined}
            onclick={async () => {
              selected = workspace;
              await tick();
              document.getElementById(workspace.id)?.focus();
            }}>{workspace.name}</a
          >
        {/each}
      </nav>
    </aside>
    <main id="main" tabindex="-1">
      <span class="badge preset-tonal-primary">Product registration</span>
      <h1>{scope ? "Engineering foundation" : "Product portfolio"}</h1>
      {#if scope}
        <p class="muted mt-4">
          The application shell is ready for development.
        </p>
        <section
          class="scope-panel"
          aria-labelledby="scope-title"
          aria-busy={scope.status === "loading"}
        >
          <h2 id="scope-title">Product context</h2>
          {#if scope.status === "loading"}
            <p role="status">Loading product context…</p>
          {:else if scope.status === "error"}
            <p role="alert">
              Product context could not be loaded. Reload to try again.
            </p>
          {:else if organizations.length === 0}
            <p role="status">
              No organizations available. Product context is not connected.
            </p>
          {:else}
            <div class="scope-controls">
              <label for="organization"
                >Organization
                <select
                  id="organization"
                  value={organization?.id ?? ""}
                  onchange={(event) => {
                    organizationId = event.currentTarget.value;
                    productId = "";
                  }}
                >
                  <option value="">Select an organization</option>
                  {#each organizations as item (item.id)}
                    <option value={item.id}>{item.name}</option>
                  {/each}
                </select>
              </label>
              <label for="product"
                >Product
                <select
                  id="product"
                  disabled={!organization || organization.products.length === 0}
                  value={product?.id ?? ""}
                  onchange={(event) => (productId = event.currentTarget.value)}
                >
                  <option value="">Select a product</option>
                  {#each organization?.products ?? [] as item (item.id)}
                    <option value={item.id}>{item.name}</option>
                  {/each}
                </select>
              </label>
            </div>
            {#if organization && organization.products.length === 0}
              <p role="status">No products available in {organization.name}.</p>
            {/if}
          {/if}
          <p class="muted" role="status">
            {organization ? organization.name : "No organization selected"} · {product
              ? product.name
              : "No product selected"}
          </p>
        </section>
      {/if}
      <section
        class="workspace-card card"
        id={selected.id}
        tabindex="-1"
        aria-labelledby="workspace-title"
      >
        <p class="workspace-label">Selected workspace</p>
        <h2 id="workspace-title">{selected.name}</h2>
        <p>{selected.description}</p>
        {#if scope}<p>
            Context: {product
              ? `${organization?.name} / ${product.name}`
              : "Select an organization and product to establish context."}
          </p>
          <p class="muted">Product capabilities are not implemented.</p>
        {:else if !["overview", "history", "execution", "operations", "administration"].includes(selected.id)}
          <p class="muted">
            This workspace is planned. Use Overview for registration, History
            for the registry timeline, and Execution, Operations and
            Administration for missions.
          </p>
        {/if}
      </section>
      {#if !scope}<RegistryPanel
          client={registryClient}
          {missionClient}
          workspace={selected.id}
        />{/if}
      <section class="design-note" aria-labelledby="design-title">
        <h2 id="design-title">Design direction</h2>
        <p>
          One accessible application will bring discovery, quality, execution,
          intelligence, collaboration, operations, administration and history
          into a shared product context.
        </p>
        <p class="muted">
          Accepted scope, technical validation and implementation progress are
          tracked separately.
        </p>
      </section>
    </main>
  </div>
</div>
