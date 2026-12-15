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
import { shellFixture } from "./dev/shell-fixtures";

afterEach(() => {
  cleanup();
  document.documentElement.classList.remove("dark");
  window.history.replaceState(null, "", "/");
});
it("communicates foundation status and provides keyboard landmarks", () => {
  render(App, { scope: shellFixture("empty") });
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
  const { container } = render(App, { scope: shellFixture("empty") });
  const result = await axe.run(container, {
    rules: { "color-contrast": { enabled: false } },
  });
  expect(result.violations).toEqual([]);
});

it("keeps all nine workspaces navigable with an explicit foundation state", async () => {
  render(App, { scope: shellFixture("empty") });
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
  render(App, { scope: shellFixture("empty") });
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
  render(App, { scope: shellFixture("empty") });
  const control = screen.getByRole("checkbox", { name: "Dark mode" });
  expect(control).not.toBeChecked();
  await fireEvent.click(control);
  await waitFor(() => expect(control).toBeChecked());
  expect(document.documentElement).toHaveClass("dark");
  await fireEvent.click(control);
  await waitFor(() => expect(control).not.toBeChecked());
  expect(document.documentElement).not.toHaveClass("dark");
});

it("limits products to the selected organization and clears stale scope", async () => {
  render(App, { scope: shellFixture("ready") });
  const organization = screen.getByRole("combobox", { name: "Organization" });
  const product = screen.getByRole("combobox", { name: "Product" });
  expect(product).toBeDisabled();
  await fireEvent.change(organization, { target: { value: "sample-studio" } });
  expect(product).toBeEnabled();
  await fireEvent.change(product, { target: { value: "sample-shop" } });
  await fireEvent.click(screen.getByRole("link", { name: "Quality" }));
  expect(
    screen.getByText("Context: Sample Studio / Sample Shop"),
  ).toBeVisible();
  expect(document.activeElement).toHaveAttribute("id", "quality");
  await fireEvent.change(product, { target: { value: "sample-booking" } });
  expect(
    screen.getByText("Context: Sample Studio / Sample Booking"),
  ).toBeVisible();
  await fireEvent.change(organization, { target: { value: "empty-studio" } });
  expect(product).toBeDisabled();
  expect(product).toHaveValue("");
  expect(
    screen.queryByRole("option", { name: "Sample Shop" }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByText("No products available in Empty Studio."),
  ).toBeVisible();
  await fireEvent.change(organization, { target: { value: "sample-studio" } });
  expect(product).toHaveValue("");
});

it.each([
  ["loading", "Loading product context…"],
  ["empty", "No organizations available. Product context is not connected."],
  ["error", "Product context could not be loaded. Reload to try again."],
])(
  "exposes the %s state without stale product controls",
  async (fixture, message) => {
    const { container } = render(App, { scope: shellFixture(fixture) });
    expect(screen.getByText(message)).toBeVisible();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(10);
    expect(
      (
        await axe.run(container, {
          rules: { "color-contrast": { enabled: false } },
        })
      ).violations,
    ).toEqual([]);
  },
);

it("rejects unknown workspace hashes and keeps the skip link out of routing", async () => {
  window.history.replaceState(null, "", "#missing");
  render(App, { scope: shellFixture("empty") });
  expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await fireEvent.click(screen.getByRole("link", { name: "History" }));
  window.history.replaceState(null, "", "#main");
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  expect(screen.getByRole("link", { name: "History" })).toHaveAttribute(
    "aria-current",
    "page",
  );
});

it("drops visible scope when the scope input fails or is replaced", async () => {
  const { rerender } = render(App, { scope: shellFixture("ready") });
  await fireEvent.change(screen.getByLabelText("Organization"), {
    target: { value: "sample-studio" },
  });
  await fireEvent.change(screen.getByLabelText("Product"), {
    target: { value: "sample-shop" },
  });
  await rerender({ scope: { status: "error" } });
  expect(
    screen.queryByText("Context: Sample Studio / Sample Shop"),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  await rerender({ scope: shellFixture("ready") });
  expect(screen.getByLabelText("Organization")).toHaveValue("");
  expect(screen.getByLabelText("Product")).toBeDisabled();
});
