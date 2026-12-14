import { afterEach, expect, it } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import "@testing-library/jest-dom/vitest";
import axe from "axe-core";
import App from "./App.svelte";

afterEach(() => {
  cleanup();
  document.documentElement.classList.remove("dark");
  window.history.replaceState(null, "", "/");
});
it("communicates foundation status and provides keyboard landmarks", () => {
  render(App);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
    "Engineering foundation",
  );
  expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute(
    "href",
    "#main",
  );
  expect(screen.getByRole("main")).toHaveAttribute("id", "main");
  expect(
    screen.getByText(/Product capabilities are not implemented/),
  ).toBeVisible();
});
it("has no automated semantic accessibility violations", async () => {
  const { container } = render(App);
  const result = await axe.run(container, {
    rules: { "color-contrast": { enabled: false } },
  });
  expect(result.violations).toEqual([]);
});

it("keeps all nine workspaces navigable with an explicit foundation state", async () => {
  render(App);
  const nav = screen.getByRole("navigation", { name: "Workspaces" });
  const names = [
    "Overview",
    "Discovery",
    "Quality",
    "Execution",
    "Intelligence",
    "Collaboration",
    "Operations",
    "Administration",
    "History",
  ];
  expect(within(nav).getAllByRole("link")).toHaveLength(9);
  for (const name of names) {
    const link = within(nav).getByRole("link", { name });
    await fireEvent.click(link);
    await waitFor(() => expect(link).toHaveAttribute("aria-current", "page"));
    expect(screen.getByRole("heading", { level: 2, name })).toBeVisible();
    expect(
      screen.getByText("Product capabilities are not implemented."),
    ).toBeVisible();
  }
});

it("restores workspace selection on deep links and browser history changes", async () => {
  window.history.replaceState(null, "", "#quality");
  render(App);
  expect(screen.getByRole("link", { name: "Quality" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  window.history.replaceState(null, "", "#history");
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  await waitFor(() =>
    expect(screen.getByRole("link", { name: "History" })).toHaveAttribute(
      "aria-current",
      "page",
    ),
  );
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  await waitFor(() =>
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    ),
  );
});

it("toggles the accessible Skeleton switch between light and dark themes", async () => {
  render(App);
  const control = screen.getByRole("checkbox", { name: "Dark mode" });
  expect(control).not.toBeChecked();
  await fireEvent.click(control);
  await waitFor(() => expect(control).toBeChecked());
  expect(document.documentElement).toHaveClass("dark");
  await fireEvent.click(control);
  await waitFor(() => expect(control).not.toBeChecked());
  expect(document.documentElement).not.toHaveClass("dark");
});
