<script lang="ts">
  import { tick } from "svelte";
  import { missionStates } from "./client";
  import type { MissionState } from "./client";
  import { describe, label } from "./format";
  import type { MissionStore } from "./store.svelte";
  let { store }: { store: MissionStore } = $props();
  async function open(id: string) {
    const epoch = store.scopeEpoch;
    await store.selectMission(id);
    await tick();
    if (epoch === store.scopeEpoch && store.missionId === id)
      document.getElementById("mission-title")?.focus();
  }
</script>

<section
  class="registry-section"
  aria-labelledby="missions-title"
  aria-busy={store.status.missions === "loading"}
>
  <h3 id="missions-title" tabindex="-1">Missions</h3>
  <label class="filter" for="mission-filter"
    >Filter by state
    <select
      id="mission-filter"
      class="select"
      value={store.stateFilter[0] ?? ""}
      onchange={(event) =>
        store.setFilter(
          event.currentTarget.value
            ? [event.currentTarget.value as MissionState]
            : [],
        )}
    >
      <option value="">All states</option>
      {#each missionStates as item (item)}<option value={item}
          >{label(item)}</option
        >{/each}
    </select>
  </label>
  {#if store.status.missions === "loading"}<p role="status">
      Loading missions…
    </p>
  {:else if store.errors.missions}<p class="registry-error" role="alert">
      {describe(store.errors.missions)}
    </p>
  {:else if store.status.missions === "ready" && store.missions.items.length === 0}
    <p>
      No missions in this product{store.stateFilter.length
        ? " with this state"
        : ""}.
    </p>
  {/if}
  <ul class="registry-list">
    {#each store.missions.items as mission (mission.mission_id)}
      <li
        aria-current={store.missionId === mission.mission_id
          ? "true"
          : undefined}
      >
        <p>
          <strong>{mission.objective || "Untitled mission"}</strong>
          <span class="muted"
            >· {label(mission.state)} · revision {mission.revision}</span
          >
        </p>
        <p class="muted">
          {mission.origins.map(label).join(", ") || "no origin"} · created
          <time datetime={mission.created_at}>{mission.created_at}</time>
          UTC{mission.unknown_effect ? " · unknown effect" : ""}
        </p>
        <button
          class="btn preset-tonal-primary"
          onclick={() => open(mission.mission_id)}
          >Open {mission.objective || "mission"}<span class="sr-only">
            created {mission.created_at}</span
          ></button
        >
      </li>
    {/each}
  </ul>
  {#if store.missions.next_cursor}
    <button
      class="btn preset-tonal-primary"
      disabled={store.morePending}
      onclick={() => store.more("missions")}>Load more missions</button
    >
  {/if}
</section>

<section
  class="registry-section"
  aria-labelledby="queue-title"
  aria-busy={store.status.queue === "loading"}
>
  <h3 id="queue-title">Queue</h3>
  <p class="muted">Eligible, claimed and uncertain work for this product.</p>
  {#if store.status.queue === "loading"}<p role="status">Loading queue…</p>
  {:else if store.errors.queue}<p class="registry-error" role="alert">
      {describe(store.errors.queue)}
    </p>
  {:else if store.status.queue === "ready" && store.queue.items.length === 0}
    <p>The queue is empty.</p>
  {/if}
  {#if store.queue.items.length}
    <div class="table-scroll">
      <table class="mission-table">
        <caption>Queued work in enqueue order</caption>
        <thead>
          <tr>
            <th scope="col">Task</th>
            <th scope="col">Status</th>
            <th scope="col">Mission state</th>
            <th scope="col">Priority</th>
            <th scope="col">Worker</th>
            <th scope="col">Attempts</th>
            <th scope="col">Mission</th>
          </tr>
        </thead>
        <tbody>
          {#each store.queue.items as item (item.assignment.assignment_id)}
            <tr>
              <th scope="row">{item.assignment.task_id}</th>
              <td>{label(item.assignment.status)}</td>
              <td>{label(item.mission_state)}</td>
              <td>{label(item.assignment.priority)}</td>
              <td
                >{item.assignment.worker_id ??
                  (item.assignment.status === "eligible"
                    ? "unclaimed"
                    : "none recorded")}</td
              >
              <td>{item.assignment.attempts}</td>
              <td>
                <button
                  class="btn btn-sm preset-tonal-primary"
                  onclick={() => open(item.assignment.mission_id)}
                  >Open<span class="sr-only">
                    mission for task {item.assignment.task_id}</span
                  ></button
                >
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
  {#if store.queue.next_cursor}
    <button
      class="btn preset-tonal-primary"
      disabled={store.morePending}
      onclick={() => store.more("queue")}>Load more queued work</button
    >
  {/if}
</section>
