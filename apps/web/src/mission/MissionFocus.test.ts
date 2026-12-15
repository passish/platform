// Focus after mission content disappears (#74): lost access, a missing mission
// and closing a mission must leave focus on a stable, meaningful element, and a
// background change must never take focus from an unrelated control.
import { afterEach, expect, it } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import "@testing-library/jest-dom/vitest";
import MissionPanel from "./MissionPanel.svelte";
import RegistryPanel from "../registry/RegistryPanel.svelte";
import { MissionClient } from "./client";
import { RegistryClient } from "../registry/client";
import { BOOKING, ORG, SHOP, missionFixture } from "./testing/fixture";

afterEach(() => {
  cleanup();
  document.body.replaceChildren();
});

/** Lets pending focus restoration (which follows a tick) run before asserting it did not. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

/** The element a forward Tab reaches next, in document order (no positive tabindex is used). */
function nextTabbable(from: Element) {
  const all = [
    ...document.querySelectorAll<HTMLElement>(
      "a[href], button, input, select, textarea, summary, [tabindex]",
    ),
  ].filter(
    (element) =>
      !(element as HTMLButtonElement).disabled &&
      element.tabIndex >= 0 &&
      !element.closest("[hidden], [inert]"),
  );
  return (
    all.find(
      (element) =>
        from.compareDocumentPosition(element) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ) ?? null
  );
}

type Grant = {
  organization_id: string;
  capabilities: string[];
  access: "organization" | "products";
  product_ids: string[] | null;
};
/** Synthetic registry: one organization with shop and booking, and a mutable session grant. */
function registry(grant: Grant | null) {
  const session = { grant, hold: null as Promise<void> | null };
  const products = [
    { id: SHOP, key: "shop", name: "Synthetic Shop" },
    { id: BOOKING, key: "booking", name: "Synthetic Booking" },
  ];
  const reply = (value: unknown, status = 200) =>
    new Response(JSON.stringify(value), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  const missing = () =>
    reply(
      {
        error: {
          code: "not_found",
          message: "Synthetic contract outcome",
          request_id: "synthetic-request",
          details: {},
        },
      },
      404,
    );
  const fetcher: typeof fetch = async (input) => {
    const url = new URL(String(input), "http://registry.invalid");
    if (url.pathname === "/api/v1/session" && session.hold) await session.hold;
    const current = session.grant;
    if (url.pathname === "/api/v1/session")
      return reply({
        capabilities: [],
        organizations: current ? [current] : [],
      });
    const parts = url.pathname.split("/").filter(Boolean).slice(2);
    if (parts.length === 1)
      return reply({
        items: current
          ? [
              {
                organization_id: ORG,
                key: "synthetic",
                display_name: "Synthetic Organization",
                revision: 1,
              },
            ]
          : [],
        next_cursor: null,
      });
    if (!current || parts[1] !== ORG) return missing();
    const visible = products.filter(
      (item) =>
        current.access === "organization" ||
        current.product_ids!.includes(item.id),
    );
    if (parts.length === 3)
      return reply({
        items: visible.map((item) => ({
          organization_id: ORG,
          product_id: item.id,
          key: item.key,
          display_name: item.name,
          revision: 1,
        })),
        next_cursor: null,
      });
    if (!visible.some((item) => item.id === parts[3])) return missing();
    return reply({ items: [], next_cursor: null });
  };
  return { fetcher, session };
}

/** A registry panel in Execution whose registry and mission share one principal. */
async function connected(grant: Grant, role: "owner" | "restricted") {
  const fixture = missionFixture({ role });
  const product = grant.access === "organization" ? SHOP : BOOKING;
  fixture.add(product, "Focus check", "running");
  const wire = registry(grant);
  // Mission reads can be held to model a response that arrives later.
  let hold: Promise<void> | null = null;
  const missionFetch: typeof fetch = async (input, init) => {
    if (hold) await hold;
    return fixture.fetcher(input, init);
  };
  render(RegistryPanel, {
    client: new RegistryClient(wire.fetcher),
    missionClient: new MissionClient(missionFetch),
    workspace: "execution",
  });
  const organization = await screen.findByRole("combobox", {
    name: "Organization",
  });
  await fireEvent.change(organization, { target: { value: ORG } });
  const productSelect = screen.getByRole("combobox", { name: "Product" });
  await waitFor(() => expect(productSelect).toBeEnabled());
  await fireEvent.change(productSelect, { target: { value: product } });
  const open = await screen.findByRole("button", { name: /Open Focus check/ });
  open.focus();
  await fireEvent.click(open);
  const title = await screen.findByRole("heading", {
    name: "Mission: Focus check",
  });
  await waitFor(() => expect(title).toHaveFocus());
  return {
    fixture,
    wire,
    hold(gate: Promise<void> | null) {
      hold = gate;
    },
  };
}

/** The organization selector rendered by the fresh session read. */
async function afterSessionRefresh() {
  await screen.findByText(
    "Your access changed. The session was refreshed; select a product again.",
  );
  return screen.getByRole("combobox", { name: "Organization" });
}

const owner: Grant = {
  organization_id: ORG,
  capabilities: ["registry:read", "registry:write"],
  access: "organization",
  product_ids: null,
};
const bookingReader: Grant = {
  organization_id: ORG,
  capabilities: ["registry:read"],
  access: "products",
  product_ids: [BOOKING],
};

it("moves focus to the organization selector after an owner's membership is removed", async () => {
  const { fixture, wire } = await connected(owner, "owner");
  const read = screen.getByRole("button", {
    name: "Read current mission state",
  });
  read.focus();
  wire.session.grant = null;
  fixture.role.value = "none";
  await fireEvent.click(read);

  const organization = await afterSessionRefresh();
  await waitFor(() => expect(organization).toHaveFocus());
  expect(
    screen.queryByRole("heading", { name: /Mission: Focus check/ }),
  ).toBeNull();
  expect(screen.queryByText("Focus check")).toBeNull();
  expect(organization).toHaveAccessibleDescription(
    "Your access changed. The session was refreshed; select a product again.",
  );
  expect(organization).toHaveValue("");
  // The next Tab skips the disabled product selector and leaves the panel.
  expect(screen.getByRole("combobox", { name: "Product" })).toBeDisabled();
  expect(nextTabbable(organization)).toBeNull();
});

it("moves focus to the organization selector after a booking reader's grant is revoked", async () => {
  const { fixture, wire } = await connected(bookingReader, "restricted");
  const read = screen.getByRole("button", {
    name: "Read current mission state",
  });
  read.focus();
  wire.session.grant = { ...bookingReader, product_ids: [] };
  fixture.role.value = "none";
  await fireEvent.click(read);

  const organization = await afterSessionRefresh();
  await waitFor(() => expect(organization).toHaveFocus());
  expect(screen.queryByText("Focus check")).toBeNull();
  expect(organization).toHaveAccessibleDescription(
    /^Your access changed\. The session was refreshed/,
  );
  // The organization is still listed; it has no readable product left.
  await fireEvent.change(organization, { target: { value: ORG } });
  await screen.findByText(/Synthetic Organization · No product selected/);
  expect(screen.getByRole("combobox", { name: "Product" })).toBeDisabled();
});

it("leaves focus on an unrelated control the user moved to before the loss arrived", async () => {
  const { fixture, wire, hold } = await connected(owner, "owner");
  let release = () => {};
  hold(new Promise<void>((resolve) => (release = resolve)));
  await fireEvent.click(
    screen.getByRole("button", { name: "Read current mission state" }),
  );
  // Elsewhere in the shell, for example the workspace navigation.
  const elsewhere = document.createElement("button");
  elsewhere.textContent = "Elsewhere";
  document.body.append(elsewhere);
  elsewhere.focus();
  wire.session.grant = null;
  fixture.role.value = "none";
  hold(null);
  release();

  await screen.findByText(
    "Your access changed. The session was refreshed; select a product again.",
  );
  expect(screen.queryByText("Focus check")).toBeNull();
  await settle();
  expect(elsewhere).toHaveFocus();
});

it("keeps focus the user moved elsewhere while the fresh session was being read", async () => {
  const { fixture, wire } = await connected(owner, "owner");
  const read = screen.getByRole("button", {
    name: "Read current mission state",
  });
  read.focus();
  fixture.role.value = "none";
  wire.session.grant = null;
  // The session read is held; the user moves on before it answers.
  let release = () => {};
  wire.session.hold = new Promise<void>((resolve) => (release = resolve));
  await fireEvent.click(read);
  await screen.findByText("Loading session and organizations…");
  const elsewhere = document.createElement("button");
  elsewhere.textContent = "Elsewhere";
  document.body.append(elsewhere);
  elsewhere.focus();
  release();
  await screen.findByText(
    "Your access changed. The session was refreshed; select a product again.",
  );
  await settle();
  expect(
    screen.getByRole("combobox", { name: "Organization" }),
  ).not.toHaveFocus();
  expect(elsewhere).toHaveFocus();
});

function panel(refreshMs?: number) {
  const fixture = missionFixture();
  const client = new MissionClient(fixture.fetcher);
  const mission = fixture.add(SHOP, "Focus check", "running");
  fixture.add(SHOP, "Other work", "queued");
  render(MissionPanel, {
    client,
    organizationId: ORG,
    productId: SHOP,
    canWrite: true,
    workspace: "execution",
    ...(refreshMs ? { refreshMs } : {}),
  });
  return { fixture, mission };
}
async function openFocusCheck() {
  const open = await screen.findByRole("button", { name: /Open Focus check/ });
  open.focus();
  await fireEvent.click(open);
  const title = await screen.findByRole("heading", {
    name: "Mission: Focus check",
  });
  await waitFor(() => expect(title).toHaveFocus());
}
function remove(fixture: ReturnType<typeof missionFixture>, id: string) {
  fixture.missions.splice(
    fixture.missions.findIndex((item) => item.id === id),
    1,
  );
}

it("moves focus to the mission list when the open mission is missing but the product is readable", async () => {
  const { fixture, mission } = panel();
  await openFocusCheck();
  const read = screen.getByRole("button", {
    name: "Read current mission state",
  });
  read.focus();
  remove(fixture, mission.id);
  await fireEvent.click(read);

  const missions = screen.getByRole("heading", { name: "Missions" });
  await waitFor(() => expect(missions).toHaveFocus());
  expect(screen.getByRole("status")).toHaveTextContent(
    "The selected mission is not available.",
  );
  expect(
    screen.queryByRole("heading", { name: /Mission: Focus check/ }),
  ).toBeNull();
  // The product stays: its list is current and the next Tab reaches the filter.
  expect(screen.getByRole("button", { name: /Open Other work/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Open Focus check/ })).toBeNull();
  expect(nextTabbable(missions)).toBe(
    screen.getByRole("combobox", { name: "Filter by state" }),
  );
});

it("moves focus to the mission list when the mission is closed", async () => {
  panel();
  await openFocusCheck();
  await fireEvent.click(screen.getByRole("button", { name: "Close mission" }));
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "Missions" })).toHaveFocus(),
  );
});

it("keeps focus on an unrelated control when a background refresh finds the mission missing", async () => {
  const { fixture, mission } = panel(20);
  await openFocusCheck();
  const filter = screen.getByRole("combobox", { name: "Filter by state" });
  await fireEvent.click(
    screen.getByRole("checkbox", { name: /Refresh every/ }),
  );
  filter.focus();
  remove(fixture, mission.id);
  await waitFor(() =>
    expect(
      screen.queryByRole("heading", { name: /Mission: Focus check/ }),
    ).toBeNull(),
  );
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent(
      "The selected mission is not available.",
    ),
  );
  await settle();
  expect(filter).toHaveFocus();
  // Stop polling before the test ends.
  await fireEvent.click(
    screen.getByRole("checkbox", { name: /Refresh every/ }),
  );
});
