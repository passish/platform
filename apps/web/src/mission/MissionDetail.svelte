<script lang="ts">
  import { tick } from "svelte";
  import AccountTable from "./AccountTable.svelte";
  import MissionControls from "./MissionControls.svelte";
  import PlanGraph from "./PlanGraph.svelte";
  import { amounts, describe, label } from "./format";
  import type { MissionStore } from "./store.svelte";
  let { store }: { store: MissionStore } = $props();
  const view = $derived(store.view);
  const snapshot = $derived(view?.mission.state);
</script>

<section
  class="registry-section mission-detail"
  aria-labelledby="mission-title"
  aria-busy={store.status.view === "loading"}
>
  <h3 id="mission-title" tabindex="-1">
    {snapshot
      ? `Mission: ${snapshot.objective || "untitled"}`
      : "Mission detail"}
  </h3>
  {#if store.status.view === "loading" && !view}
    <p role="status">Loading mission…</p>
  {:else if store.errors.view && !view}
    <p class="registry-error" role="alert">{describe(store.errors.view)}</p>
  {/if}
  {#if view && snapshot}
    <div class="registry-actions">
      <button
        class="btn preset-tonal-primary"
        disabled={store.status.view === "loading"}
        onclick={() => store.refreshMission()}
        >Read current mission state</button
      >
      <button
        class="btn preset-tonal-surface"
        onclick={async () => {
          const epoch = store.scopeEpoch;
          await store.selectMission("");
          await tick();
          // The focused button is gone with the detail; the list is next.
          if (epoch === store.scopeEpoch && !store.missionId)
            document.getElementById("missions-title")?.focus();
        }}>Close mission</button
      >
    </div>
    {#if store.stale || store.errors.view}
      <p class="registry-error" role="status">
        Shown data may be outdated{store.errors.view
          ? `: ${describe(store.errors.view)}`
          : ". It changed since your last command."} Read the current state before
        acting.
      </p>
    {/if}
    <dl class="facts">
      <dt>State</dt>
      <dd>
        {label(snapshot.state)}{snapshot.blocked_from
          ? ` (from ${label(snapshot.blocked_from)})`
          : ""}
      </dd>
      <dt>Revision</dt>
      <dd>{snapshot.revision}</dd>
      <dt>Read at (UTC)</dt>
      <dd><time datetime={store.viewReadAt}>{store.viewReadAt}</time></dd>
      <dt>Origin</dt>
      <dd>
        {snapshot.origins
          .map((o) =>
            o.kind === "policy"
              ? `policy ${o.policy_id} revision ${o.policy_revision}`
              : `explicit request by ${o.principal_id}`,
          )
          .join("; ") || "none"}
      </dd>
      <dt>Reason</dt>
      <dd>
        {snapshot.reason
          ? `${label(snapshot.reason.code)}${snapshot.reason.detail ? `: ${snapshot.reason.detail}` : ""}`
          : "none"}
      </dd>
      <dt>Created (UTC)</dt>
      <dd><time datetime={snapshot.created_at}>{snapshot.created_at}</time></dd>
      <dt>Mission ID</dt>
      <dd>{view.mission.mission_id}</dd>
    </dl>
    <MissionControls {store} {view} />
    <section class="registry-section" aria-labelledby="approval-title">
      <h4 id="approval-title">Approval</h4>
      {#if snapshot.approval}
        <p>
          Approved by {snapshot.approval.approver_id} for plan revision {snapshot
            .approval.plan_revision}, permitting {snapshot.approval
            .permitted_actions.length
            ? snapshot.approval.permitted_actions.join(", ")
            : "no actions"}, until
          <time datetime={snapshot.approval.expires_at}
            >{snapshot.approval.expires_at}</time
          > UTC.
        </p>
      {:else if snapshot.state === "awaiting_approval"}
        <p>
          Awaiting an owner decision on plan revision {view.mission.plans.at(-1)
            ?.revision}.
        </p>
      {:else}
        <p>No approval is recorded.</p>
      {/if}
      <p class="muted">
        Renewals used: {snapshot.approval_renewals}. The owner role stands in
        for approval authority; no separate approver role exists yet.
      </p>
    </section>
    <PlanGraph tasks={view.tasks} plan={view.mission.plans.at(-1)} />
    <section class="registry-section" aria-labelledby="budget-title">
      <h4 id="budget-title">Budget and holds</h4>
      <AccountTable account={view.budget} caption="Mission budget" />
      {#if view.holds.length === 0}
        <p>No reservation holds are retained for this mission.</p>
      {:else}
        <ul class="registry-list">
          {#each view.holds as hold (hold.reservation_id)}
            <li>
              <p>
                <strong>{label(hold.purpose)} hold</strong> · {label(
                  hold.status,
                )}
              </p>
              <p>Held: {amounts(hold.held)}. Used: {amounts(hold.used)}.</p>
              <p class="muted">
                Expires <time datetime={hold.expires_at}>{hold.expires_at}</time
                >
                UTC{hold.assignment_id
                  ? ` · assignment ${hold.assignment_id}`
                  : ""}
              </p>
            </li>
          {/each}
        </ul>
      {/if}
    </section>
    <section class="registry-section" aria-labelledby="evidence-title">
      <h4 id="evidence-title">Evidence and cleanup</h4>
      <p>
        Evidence status: <strong>{label(snapshot.evidence)}</strong>. Status
        only: no evidence artifacts are stored yet.
      </p>
      <p>
        Cleanup: <strong>{label(snapshot.cleanup.status)}</strong>{snapshot
          .cleanup.confirmation_ref
          ? ` · confirmation ${snapshot.cleanup.confirmation_ref}`
          : ""}{snapshot.cleanup.retry_by
          ? ` · retry by ${snapshot.cleanup.retry_by} UTC`
          : ""}
      </p>
    </section>
    <section class="registry-section" aria-labelledby="recovery-title">
      <h4 id="recovery-title">Recovery</h4>
      <p>
        Unknown effect: <strong
          >{view.recovery.unknown_effect ? "yes" : "no"}</strong
        >. Recoveries used: {snapshot.recoveries}.
      </p>
      {#if view.recovery.rounds.length === 0}
        <p>No recovery rounds are recorded.</p>
      {:else}
        <div class="table-scroll">
          <table class="mission-table">
            <caption>Recovery rounds, settled from target evidence</caption>
            <thead>
              <tr>
                <th scope="col">Started (UTC)</th>
                <th scope="col">Operation</th>
                <th scope="col">Generation</th>
                <th scope="col">Result</th>
                <th scope="col">Proof</th>
                <th scope="col">Fenced through</th>
                <th scope="col">Decision</th>
              </tr>
            </thead>
            <tbody>
              {#each view.recovery.rounds as round (round.round_id)}
                <tr>
                  <th scope="row"
                    ><time datetime={round.started_at}>{round.started_at}</time
                    ></th
                  >
                  <td>{round.operation_key}</td>
                  <td>{round.generation}</td>
                  <td
                    >{round.result === null
                      ? "not finished"
                      : label(round.result)}</td
                  >
                  <td>{round.proof === null ? "none" : label(round.proof)}</td>
                  <td>{round.fenced_through ?? "none"}</td>
                  <td
                    >{round.decision === null
                      ? "pending"
                      : label(round.decision)}</td
                  >
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    </section>
    <section
      class="registry-section"
      aria-labelledby="timeline-title"
      aria-busy={store.status.timeline === "loading"}
    >
      <h4 id="timeline-title">Timeline</h4>
      {#if store.status.timeline === "loading"}<p role="status">
          Loading timeline…
        </p>{/if}
      {#if store.errors.timeline}
        <p class="registry-error" role="alert">
          {describe(store.errors.timeline)}
        </p>
      {/if}
      <h5>Revision history</h5>
      {#if store.status.timeline === "ready" && store.history.length === 0}
        <p>No revisions are recorded.</p>
      {/if}
      <ol class="registry-list">
        {#each store.history as event (event.event_id)}
          <li>
            <p>
              <strong>Revision {event.revision}: {label(event.command)}</strong>
              · {event.from_state ? `${label(event.from_state)} → ` : ""}{label(
                event.to_state,
              )}
            </p>
            {#if event.reason}<p>
                Reason: {label(event.reason.code)}{event.reason.detail
                  ? ` (${event.reason.detail})`
                  : ""}
              </p>{/if}
            <p class="muted">
              <time datetime={event.occurred_at}>{event.occurred_at}</time> UTC
              ·
              {label(event.actor_kind)}
              {event.actor_id}
            </p>
          </li>
        {/each}
      </ol>
      {#if store.historyNext !== null}
        <button
          class="btn preset-tonal-primary"
          disabled={store.morePending}
          onclick={() => store.moreTimeline("history")}
          >Load more revisions</button
        >
      {/if}
      <h5>Activity log</h5>
      <p class="muted">
        Admission, claim, delivery, recovery and stop entries. Details are log
        documents, not a versioned contract.
      </p>
      {#if store.status.timeline === "ready" && store.activity.length === 0}
        <p>No activity is recorded.</p>
      {/if}
      <ol class="registry-list">
        {#each store.activity as entry (entry.position)}
          <li>
            <p>
              <strong>{label(entry.event_type)}</strong> · entry {entry.position}
            </p>
            <p class="muted">
              <time datetime={entry.recorded_at}>{entry.recorded_at}</time> UTC
            </p>
            {#if entry.detail !== null && entry.detail !== undefined}
              <details>
                <summary>Log detail for entry {entry.position}</summary>
                <pre class="log-detail">{JSON.stringify(
                    entry.detail,
                    null,
                    2,
                  )}</pre>
              </details>
            {/if}
          </li>
        {/each}
      </ol>
      {#if store.activityNext !== null}
        <button
          class="btn preset-tonal-primary"
          disabled={store.morePending}
          onclick={() => store.moreTimeline("activity")}
          >Load more activity</button
        >
      {/if}
    </section>
  {/if}
</section>
