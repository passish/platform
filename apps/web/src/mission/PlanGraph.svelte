<script lang="ts">
  import type { PlanDto, TaskView } from "./client";
  import { conditional, label, place } from "./format";
  let { tasks, plan }: { tasks: TaskView[]; plan: PlanDto | undefined } =
    $props();
  const W = 168,
    H = 64,
    GX = 56,
    GY = 24;
  const positions = $derived(place(tasks, W + GX, H + GY));
  const width = $derived(
    Math.max(0, ...[...positions.values()].map((p) => p.x + W + 8)),
  );
  const height = $derived(
    Math.max(0, ...[...positions.values()].map((p) => p.y + H + 8)),
  );
  const edges = $derived(
    tasks.flatMap((task) =>
      task.after.map((before) => ({
        before,
        after: task.task_id,
        kind:
          plan?.edges.find(
            (e) => e.before === before && e.after === task.task_id,
          )?.kind ?? "sequential",
      })),
    ),
  );
  const refused = $derived(conditional(plan));
  const summary = $derived(
    `Plan revision ${plan?.revision ?? "unknown"}: ${tasks.length} tasks and ${edges.length} dependencies. The task table below lists the same information.`,
  );
  const status = (task: TaskView) =>
    task.status === null ? "not dispatched" : label(task.status);
</script>

<section class="registry-section" aria-labelledby="plan-title">
  <h4 id="plan-title">Plan dependencies</h4>
  {#if tasks.length === 0}
    <p>
      No plan has been submitted. Planning is a runtime operation; this view
      never generates or infers a plan.
    </p>
  {:else}
    <!-- Scrollable regions must be keyboard reachable (WCAG 2.1.1). -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div
      class="graph-scroll"
      role="region"
      aria-label="Plan graph, scrollable"
      tabindex="0"
    >
      <svg
        role="img"
        aria-labelledby="plan-graph-summary"
        viewBox={`0 0 ${width} ${height}`}
        {width}
        {height}
      >
        <title id="plan-graph-summary">{summary}</title>
        <defs>
          <marker
            id="plan-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" class="graph-arrow" />
          </marker>
        </defs>
        {#each edges as edge (`${edge.before}>${edge.after}`)}
          {@const from = positions.get(edge.before)}
          {@const to = positions.get(edge.after)}
          {#if from && to}
            <path
              class="graph-edge"
              stroke-dasharray={edge.kind === "conditional" ? "6 4" : undefined}
              d={`M ${from.x + W} ${from.y + H / 2} C ${from.x + W + GX / 2} ${from.y + H / 2}, ${to.x - GX / 2} ${to.y + H / 2}, ${to.x} ${to.y + H / 2}`}
              marker-end="url(#plan-arrow)"
            />
          {/if}
        {/each}
        {#each tasks as task (task.task_id)}
          {@const p = positions.get(task.task_id)!}
          <g transform={`translate(${p.x} ${p.y})`}>
            <rect
              class={`graph-node graph-${task.status ?? "none"}`}
              width={W}
              height={H}
              rx="8"
            />
            <text x="10" y="24" class="graph-label"
              >{task.task_id.length > 18
                ? `${task.task_id.slice(0, 17)}…`
                : task.task_id}</text
            >
            <text x="10" y="46" class="graph-status">{status(task)}</text>
          </g>
        {/each}
      </svg>
    </div>
    {#if refused.length}
      <p>
        Conditional dependencies (dashed) are refused at dispatch until a
        trusted condition evaluator exists.
      </p>
    {/if}
    <div class="table-scroll">
      <table class="mission-table">
        <caption
          >Tasks for plan revision {plan?.revision ?? "unknown"}, in plan order</caption
        >
        <thead>
          <tr>
            <th scope="col">Task</th>
            <th scope="col">Depends on</th>
            <th scope="col">Status</th>
            <th scope="col">Delivery</th>
            <th scope="col">Attempts</th>
            <th scope="col">Generation</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody>
          {#each tasks as task (task.task_id)}
            <tr>
              <th scope="row">{task.task_id}</th>
              <td>{task.after.length ? task.after.join(", ") : "none"}</td>
              <td>{status(task)}</td>
              <td>{task.delivery === null ? "none" : label(task.delivery)}</td>
              <td
                >{task.attempts === null
                  ? "none"
                  : `${task.attempts} of ${task.max_attempts}`}</td
              >
              <td>{task.generation ?? "none"}</td>
              <td>{task.actions.length ? task.actions.join(", ") : "none"}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</section>
