<script lang="ts">
  import { onMount, tick } from "svelte";
  import ThemeSwitch from "./ui/ThemeSwitch.svelte";
  import { workspaces } from "./workspaces";

  let selected = $state<(typeof workspaces)[number]>(workspaces[0]);

  onMount(() => {
    const syncHash = () => {
      if (window.location.hash === "#main") return;
      selected =
        workspaces.find(({ id }) => `#${id}` === window.location.hash) ??
        workspaces[0];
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
      <span class="badge preset-tonal-primary">Phase 0 · Foundation</span>
      <h1>Engineering foundation</h1>
      <p class="muted mt-4">The application shell is ready for development.</p>
      <section
        class="workspace-card card"
        id={selected.id}
        tabindex="-1"
        aria-labelledby="workspace-title"
      >
        <p class="workspace-label">Selected workspace</p>
        <h2 id="workspace-title">{selected.name}</h2>
        <p>{selected.description}</p>
        <p class="muted">Product capabilities are not implemented.</p>
      </section>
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
