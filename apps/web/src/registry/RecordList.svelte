<script lang="ts">
  import { tick } from "svelte";
  import { recordId } from "./client";
  import type { Kind, RecordDto, Registration, Rename } from "./client";
  import RecordForm from "./RecordForm.svelte";
  import type { RegistryStore } from "./store.svelte";
  let { kind, store }: { kind: Kind; store: RegistryStore } = $props();
  const title = $derived(kind[0].toUpperCase() + kind.slice(1));
  const status = $derived(
    kind === "organizations"
      ? store.sessionStatus
      : kind === "products"
        ? store.productsStatus
        : store.detailsStatus,
  );
  const busy = $derived(store.mutationPending || status === "loading");
  async function save(command: Registration | Rename, record?: RecordDto) {
    const result = await store.save(kind, command, record);
    const epoch = store.scopeEpoch;
    await tick();
    if (result.status === "saved" && epoch === store.scopeEpoch) {
      (
        document.getElementById(`record-${recordId(kind, result.record)}`) ??
        document.getElementById(`${kind}-title`)
      )?.focus();
    }
    return result;
  }
  async function reveal(id: string) {
    let found;
    if (kind === "organizations") {
      if (
        !store.organizations.items.some((item) => item.organization_id === id)
      )
        await store.more(kind);
      found = store.organizations.items.some(
        (item) => item.organization_id === id,
      );
    } else found = await store.reveal(kind, id);
    const epoch = store.scopeEpoch;
    await tick();
    if (found && epoch === store.scopeEpoch)
      document.getElementById(`record-${id}`)?.focus();
    return found;
  }
</script>

<section
  class="registry-section"
  aria-labelledby={`${kind}-title`}
  aria-busy={status === "loading"}
>
  <h3 id={`${kind}-title`} tabindex="-1">{title}</h3>
  {#if status === "loading"}<p role="status">Loading {kind}…</p>
  {:else if status === "error"}<p>
      Could not read {kind}. Refresh the registry to try again.
    </p>
  {:else if store[kind].items.length === 0}<p>
      No {kind} available in this scope.
    </p>{/if}
  <ul class="registry-list">
    {#each store[kind].items as record (recordId(kind, record))}
      <li id={`record-${recordId(kind, record)}`} tabindex="-1">
        <p>
          <strong>{record.display_name}</strong>
          <span class="muted">· {record.key} · revision {record.revision}</span>
        </p>
        {#if kind === "products"}<button
            type="button"
            class="btn preset-tonal-primary"
            onclick={() => store.selectProduct(record.product_id!)}
            >Open {record.display_name}</button
          >{/if}
        {#if kind !== "organizations" && store.canWrite}
          <details>
            <summary>Rename {record.display_name}</summary>
            <RecordForm
              {kind}
              {record}
              disabled={busy}
              onsave={(command) => save(command, record)}
              onreload={() => store.refreshRecord(kind, recordId(kind, record))}
              onduplicate={reveal}
            />
          </details>
        {/if}
      </li>
    {/each}
  </ul>
  {#if store[kind].next_cursor}<button
      class="btn preset-tonal-primary"
      disabled={store.morePending}
      onclick={() => store.more(kind)}>Load more {kind}</button
    >{/if}
  {#if kind === "organizations" ? store.session?.capabilities.includes("platform:organizations:create") : store.canWrite}
    <details>
      <summary>Register {kind.slice(0, -1)}</summary>
      <RecordForm
        {kind}
        disabled={busy}
        onsave={(command) => save(command)}
        onreload={async () => {
          await store.reload();
          return store.error === null;
        }}
        onduplicate={reveal}
      />
    </details>
  {/if}
</section>
