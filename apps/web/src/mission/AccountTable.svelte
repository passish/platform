<script lang="ts">
  import type { Account } from "./client";
  import { label } from "./format";
  let { account, caption }: { account: Account | null; caption: string } =
    $props();
  const kinds = $derived(
    account
      ? [
          ...new Set(
            [
              account.capacity,
              account.cleanup_reserve,
              account.reserved,
              account.consumed,
              account.overrun,
            ].flatMap((item) => Object.keys(item)),
          ),
        ].sort()
      : [],
  );
</script>

{#if account === null}
  <p>{caption}: not configured. Admission refuses work against it.</p>
{:else if kinds.length === 0}
  <p>{caption}: configured with no resource limits recorded.</p>
{:else}
  <div class="table-scroll">
    <table class="mission-table">
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Resource</th>
          <th scope="col">Capacity</th>
          <th scope="col">Cleanup reserve</th>
          <th scope="col">Reserved</th>
          <th scope="col">Consumed</th>
          <th scope="col">Overrun</th>
        </tr>
      </thead>
      <tbody>
        {#each kinds as kind (kind)}
          <tr>
            <th scope="row">{label(kind)}</th>
            <td>{account.capacity[kind] ?? 0}</td>
            <td>{account.cleanup_reserve[kind] ?? 0}</td>
            <td>{account.reserved[kind] ?? 0}</td>
            <td>{account.consumed[kind] ?? 0}</td>
            <td>{account.overrun[kind] ?? 0}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{/if}
