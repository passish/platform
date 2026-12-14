<script lang="ts">
  import { onMount } from "svelte";
  import { Switch } from "@skeletonlabs/skeleton-svelte";

  let dark = $state(false);

  onMount(() => {
    dark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  });

  $effect(() => {
    document.documentElement.classList.toggle("dark", dark);
  });
</script>

<Switch checked={dark} onCheckedChange={({ checked }) => (dark = checked)}>
  <Switch.Label>Dark mode</Switch.Label>
  <Switch.Control>
    <Switch.Thumb />
  </Switch.Control>
  <Switch.HiddenInput />
</Switch>
