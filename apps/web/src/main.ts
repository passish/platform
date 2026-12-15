import { mount } from "svelte";
import App from "./App.svelte";
import "./style.css";

async function start() {
  const scope = import.meta.env.DEV
    ? (await import("./dev/shell-fixtures")).shellFixture(
        new URLSearchParams(window.location.search).get("shell-fixture"),
      )
    : undefined;
  mount(App, { target: document.getElementById("root")!, props: { scope } });
}

void start();
