import { afterEach, expect, it, vi } from "vitest";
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
import RegistryPanel from "./RegistryPanel.svelte";
import RecordForm from "./RecordForm.svelte";
import { RegistryClient, RegistryError } from "./client";
import { registryFixture } from "./testing/fixture";

const organization = "00000000-0000-4000-8000-000000000001";
const product = "00000000-0000-4000-8000-000000000101";
const row = {
  organization_id: organization,
  product_id: product,
  key: "shop",
  display_name: "Synthetic Shop",
  revision: 1,
};
afterEach(cleanup);
it("keeps registration input through read-before-retry after an ambiguous failure", async () => {
  const client = clientWith();
  vi.spyOn(client, "register").mockRejectedValueOnce(
    new RegistryError("unavailable"),
  );
  render(RegistryPanel, { client, workspace: "overview" });
  await screen.findByRole("option", { name: "Synthetic Studio" });
  await fireEvent.change(screen.getByLabelText("Organization"), {
    target: { value: organization },
  });
  await screen.findByRole("option", { name: "Synthetic Shop" });
  await fireEvent.click(
    screen.getByText("Register product", { selector: "summary" }),
  );
  const form = screen.getByRole("form", { name: "Register product" });
  await fireEvent.input(within(form).getByLabelText("Key"), {
    target: { value: "booking" },
  });
  await fireEvent.input(within(form).getByLabelText("Display name"), {
    target: { value: "Retained booking" },
  });
  await fireEvent.submit(form);
  expect(await within(form).findByRole("alert")).toHaveTextContent(
    "Read the current state",
  );
  expect(within(form).getByRole("button", { name: "Register" })).toBeDisabled();
  await fireEvent.click(
    within(form).getByRole("button", { name: "Read current state" }),
  );
  await waitFor(() =>
    expect(
      within(form).getByRole("button", { name: "Register" }),
    ).toBeEnabled(),
  );
  expect(within(form).getByLabelText("Display name")).toHaveValue(
    "Retained booking",
  );
  expect(within(form).getByLabelText("Key")).toHaveValue("booking");
  expect(client.register).toHaveBeenCalledTimes(1);
});
it("registers an organization, two products and children over the wire fixture and isolates history", async () => {
  const fixture = registryFixture();
  const { rerender } = render(RegistryPanel, {
    client: new RegistryClient(fixture.fetcher),
    workspace: "overview",
  });
  await screen.findByText("No organizations available in this scope.");
  async function register(kind: string, key: string, display_name: string) {
    const form = screen.getByRole("form", {
      name: `Register ${kind}`,
      hidden: true,
    });
    await fireEvent.input(within(form).getByLabelText("Key"), {
      target: { value: key },
    });
    await fireEvent.input(within(form).getByLabelText("Display name"), {
      target: { value: display_name },
    });
    await fireEvent.submit(form);
  }
  await register("organization", "studio", "Synthetic Studio");
  const option = await screen.findByRole("option", {
    name: "Synthetic Studio",
  });
  await fireEvent.change(screen.getByLabelText("Organization"), {
    target: { value: (option as HTMLOptionElement).value },
  });
  await screen.findByText("No products available in this scope.");
  await register("product", "shop", "Synthetic Shop");
  await screen.findByText("No systems available in this scope.");
  const shop = (screen.getByLabelText("Product") as HTMLSelectElement).value;
  await register("system", "storefront", "Synthetic Storefront");
  await screen.findByText("Synthetic Storefront", { selector: "strong" });
  await register("environment", "test", "Synthetic Shop Test");
  await screen.findByText("Synthetic Shop Test", { selector: "strong" });
  await register("product", "booking", "Synthetic Booking");
  await screen.findByText("No systems available in this scope.");
  await rerender({ workspace: "history" });
  expect(screen.getByText("Synthetic Booking (booking)")).toBeVisible();
  expect(
    screen.queryByText("Synthetic Storefront (storefront)"),
  ).not.toBeInTheDocument();
  await fireEvent.change(screen.getByLabelText("Product"), {
    target: { value: shop },
  });
  expect(
    await screen.findByText("Synthetic Storefront (storefront)"),
  ).toBeVisible();
  expect(
    fixture.requests.some(
      (item) => item.method === "POST" && item.path.endsWith("/environments"),
    ),
  ).toBe(true);
});
function clientWith(write = true) {
  const client = new RegistryClient();
  vi.spyOn(client, "session").mockResolvedValue({
    capabilities: ["platform:organizations:create"],
    organizations: [
      {
        organization_id: organization,
        capabilities: write
          ? ["registry:read", "registry:write"]
          : ["registry:read"],
        access: "organization",
        product_ids: null,
      },
    ],
  });
  vi.spyOn(client, "list").mockImplementation(async (kind) => ({
    items:
      kind === "organizations"
        ? [{ ...row, display_name: "Synthetic Studio" }]
        : kind === "products"
          ? [row]
          : [],
    next_cursor: null,
  }));
  vi.spyOn(client, "history").mockResolvedValue({
    items: [
      {
        schema_version: 1,
        event_id: "00000000-0000-4000-8000-000000000201",
        event_type: "registry.system_registered",
        organization_id: organization,
        product_id: product,
        entity_id: "00000000-0000-4000-8000-000000000301",
        entity_kind: "system",
        revision: 1,
        actor_id: "synthetic-owner",
        request_id: "synthetic-request",
        occurred_at: "2026-01-01T10:00:00Z",
        recorded_at: "2026-01-01T10:00:00Z",
        payload: {
          action: "registered",
          key: "storefront",
          display_name: "Synthetic Storefront",
        },
      },
    ],
    next_cursor: null,
  });
  return client;
}
async function selectScope() {
  await screen.findByRole("option", { name: "Synthetic Studio" });
  await fireEvent.change(screen.getByLabelText("Organization"), {
    target: { value: organization },
  });
  await screen.findByRole("option", { name: "Synthetic Shop" });
  await fireEvent.change(screen.getByLabelText("Product"), {
    target: { value: product },
  });
  await screen.findByText("No systems available in this scope.");
}

it("renders scoped portfolio, child empty states and readable product history", async () => {
  const { rerender, container } = render(RegistryPanel, {
    client: clientWith(),
    workspace: "overview",
  });
  await selectScope();
  expect(
    screen.getByText("No environments available in this scope."),
  ).toBeVisible();
  expect(
    (
      await axe.run(container, {
        rules: { "color-contrast": { enabled: false } },
      })
    ).violations,
  ).toEqual([]);
  await rerender({ workspace: "history" });
  expect(screen.getByText("system registered")).toBeVisible();
  expect(screen.getByText("Synthetic Storefront (storefront)")).toBeVisible();
  expect(screen.getByLabelText("Product")).toHaveValue(product);
});

it("hides mutation affordances for read-only grants while keeping scope navigation", async () => {
  render(RegistryPanel, { client: clientWith(false), workspace: "overview" });
  await selectScope();
  expect(screen.queryByText("Register product")).not.toBeInTheDocument();
  expect(screen.queryByText("Rename Synthetic Shop")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Organization")).toBeEnabled();
});

it("labels local field errors and focuses the first invalid input", async () => {
  const save = vi.fn();
  render(RecordForm, {
    kind: "products",
    onsave: save,
    onreload: vi.fn(),
    onduplicate: vi.fn(),
  });
  const form = screen.getByRole("form", { name: "Register product" });
  await fireEvent.submit(form);
  expect(save).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Key")).toHaveFocus();
  expect(screen.getByLabelText("Key")).toHaveAttribute(
    "aria-describedby",
    expect.stringContaining("key-error"),
  );
});

it("retains stale edits and submits only the freshly read revision after explicit retry", async () => {
  const save = vi
    .fn()
    .mockResolvedValueOnce({
      status: "error",
      error: new RegistryError("stale_revision", [], undefined, 2),
    })
    .mockResolvedValueOnce({
      status: "saved",
      record: { ...row, revision: 3 },
    });
  const { rerender } = render(RecordForm, {
    kind: "products",
    record: row,
    onsave: save,
    onreload: vi.fn().mockResolvedValue(true),
    onduplicate: vi.fn(),
  });
  await fireEvent.input(screen.getByLabelText("Display name"), {
    target: { value: "My retained edit" },
  });
  await fireEvent.submit(screen.getByRole("form"));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This record has changed",
  );
  expect(screen.getByRole("button", { name: "Save name" })).toBeDisabled();
  await fireEvent.click(
    screen.getByRole("button", { name: "Read current state" }),
  );
  await rerender({ record: { ...row, revision: 2 } });
  expect(screen.getByLabelText("Display name")).toHaveValue("My retained edit");
  await fireEvent.submit(screen.getByRole("form"));
  expect(save.mock.calls[1][0]).toEqual({
    display_name: "My retained edit",
    expected_revision: 2,
  });
});

it("connects server field errors and exposes the duplicate record action", async () => {
  const save = vi
    .fn()
    .mockResolvedValueOnce({
      status: "error",
      error: new RegistryError("invalid_input", [
        { path: "/display_name", reason: "out_of_range" },
      ]),
    })
    .mockResolvedValueOnce({
      status: "error",
      error: new RegistryError("duplicate_key", [], product),
    });
  const duplicate = vi.fn().mockResolvedValue(true);
  render(RecordForm, {
    kind: "products",
    onsave: save,
    onreload: vi.fn(),
    onduplicate: duplicate,
  });
  await fireEvent.input(screen.getByLabelText("Key"), {
    target: { value: "shop" },
  });
  await fireEvent.input(screen.getByLabelText("Display name"), {
    target: { value: "Synthetic Shop" },
  });
  await fireEvent.submit(screen.getByRole("form"));
  await waitFor(() =>
    expect(screen.getByLabelText("Display name")).toHaveFocus(),
  );
  expect(screen.getByLabelText("Display name")).toHaveAttribute(
    "aria-invalid",
    "true",
  );
  await fireEvent.submit(screen.getByRole("form"));
  await fireEvent.click(
    await screen.findByRole("button", { name: "View existing record" }),
  );
  expect(duplicate).toHaveBeenCalledWith(product);
});

it.each(["unauthenticated", "forbidden", "not_found", "unavailable"] as const)(
  "communicates %s without exposing transport details",
  async (code) => {
    const client = clientWith();
    vi.mocked(client.session).mockRejectedValue(new RegistryError(code));
    const { container } = render(RegistryPanel, {
      client,
      workspace: "overview",
    });
    const error = await screen.findByRole("alert");
    expect(error.textContent).toBe(new RegistryError(code).message);
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(
      within(container).getByRole("button", { name: "Refresh session" }),
    ).toBeEnabled();
  },
);
