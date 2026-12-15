<script lang="ts">
  import { tick, untrack } from "svelte";
  import type { Kind, RecordDto, Registration, Rename } from "./client";
  import { RegistryError, recordId } from "./client";
  import type { SaveResult } from "./store.svelte";

  let {
    kind,
    record,
    disabled = false,
    onsave,
    onreload,
    onduplicate,
  }: {
    kind: Kind;
    record?: RecordDto;
    disabled?: boolean;
    onsave: (command: Registration | Rename) => Promise<SaveResult>;
    onreload: () => Promise<boolean>;
    onduplicate: (id: string) => Promise<boolean>;
  } = $props();
  const id = $derived(`${kind}-${record ? recordId(kind, record) : "new"}`);
  let name = $state(untrack(() => record?.display_name ?? ""));
  let key = $state("");
  let error = $state<RegistryError | null>(null);
  let pending = $state(false);
  let reconciled = $state(true);
  let message = $state("");
  const fieldError = (field: string) =>
    error?.fields
      .find((item) => item.path === `/${field}`)
      ?.reason.replaceAll("_", " ");
  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (pending || disabled || !reconciled) return;
    message = "";
    const fields = [];
    if (!name.trim())
      fields.push({ path: "/display_name", reason: "required" as const });
    else if ([...name.trim()].length > 120)
      fields.push({ path: "/display_name", reason: "out_of_range" as const });
    if (!record && !/^[a-z][a-z0-9-]{0,62}$/.test(key))
      fields.push({ path: "/key", reason: "invalid_format" as const });
    if (fields.length) error = new RegistryError("invalid_input", fields);
    else {
      pending = true;
      const result = await onsave(
        record
          ? { display_name: name.trim(), expected_revision: record.revision }
          : { key, display_name: name.trim() },
      );
      pending = false;
      if (result.status === "discarded") return;
      error = result.status === "error" ? result.error : null;
      reconciled =
        error?.code !== "unavailable" &&
        error?.code !== "stale_revision" &&
        error?.code !== "invalid_response";
      if (result.status === "saved") {
        if (!record) {
          name = "";
          key = "";
        }
        message = "Saved.";
      }
    }
    await tick();
    if (error)
      document
        .getElementById(
          fieldError("key")
            ? `${id}-key`
            : fieldError("display_name")
              ? `${id}-name`
              : `${id}-error`,
        )
        ?.focus();
  }
  async function readCurrent() {
    pending = true;
    reconciled = await onreload();
    pending = false;
    message = reconciled
      ? "Current state loaded. Review your input, then submit explicitly."
      : "Current state could not be loaded. Your input is retained.";
  }
</script>

<form
  class="registry-form"
  aria-label={`${record ? "Rename" : "Register"} ${kind.slice(0, -1)}`}
  aria-busy={pending}
  novalidate
  onsubmit={submit}
>
  {#if record}<p class="muted">
      Key: {record.key} · Revision {record.revision}
    </p>{/if}
  {#if !record}
    <label for={`${id}-key`}>Key</label>
    <input
      class="input"
      id={`${id}-key`}
      bind:value={key}
      required
      maxlength="63"
      autocomplete="off"
      aria-invalid={Boolean(fieldError("key"))}
      aria-describedby={`${id}-key-help${fieldError("key") ? ` ${id}-key-error` : ""}`}
    />
    <p class="muted" id={`${id}-key-help`}>
      Lowercase letters, digits and hyphens; start with a letter. Keys cannot be
      changed.
    </p>
    {#if fieldError("key")}<p id={`${id}-key-error`}>
        Key: {fieldError("key")}
      </p>{/if}
  {/if}
  <label for={`${id}-name`}>Display name</label>
  <input
    class="input"
    id={`${id}-name`}
    bind:value={name}
    required
    autocomplete="off"
    aria-invalid={Boolean(fieldError("display_name"))}
    aria-describedby={fieldError("display_name")
      ? `${id}-name-error`
      : undefined}
  />
  {#if fieldError("display_name")}<p id={`${id}-name-error`}>
      Display name: {fieldError("display_name")}
    </p>{/if}
  {#if error}
    <div class="registry-error" role="alert" id={`${id}-error`} tabindex="-1">
      <p>{error.message}</p>
      {#if error.code === "stale_revision"}<p>
          Current server revision: {error.currentRevision ?? "unknown"}. Your
          display name has been retained.
        </p>{/if}
      {#if error.existingId}
        <button
          type="button"
          class="btn preset-tonal-primary"
          onclick={async () => {
            const found = await onduplicate(error!.existingId!);
            message = found
              ? "Existing record opened."
              : "Existing record is not in the loaded page. Load another page and try again.";
          }}>View existing record</button
        >
      {/if}
      {#if !reconciled}<button
          class="btn preset-tonal-primary"
          type="button"
          disabled={pending || disabled}
          onclick={readCurrent}>Read current state</button
        >{/if}
    </div>
  {/if}
  <button
    class="btn preset-filled-primary-700-300"
    type="submit"
    disabled={pending || disabled || !reconciled}
    >{pending ? "Working…" : record ? "Save name" : "Register"}</button
  >
  <p role="status">{message}</p>
</form>
