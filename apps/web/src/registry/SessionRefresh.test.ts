// Refresh session (#78): keyboard focus stays on a stable control through the
// read, actual loss of access is announced in a persistent status region without
// naming what was revoked, unchanged or reordered grants are not reported as a
// loss, and focus the user moved elsewhere during the read is kept.
import { afterEach, expect, it } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import "@testing-library/jest-dom/vitest";
import RegistryPanel from "./RegistryPanel.svelte";
import { RegistryClient } from "./client";
import type { OrganizationGrant } from "./client";
import { MissionClient } from "../mission/client";
import { BOOKING, ORG, SHOP, missionFixture } from "../mission/testing/fixture";

const OTHER = "00000000-0000-4000-8000-000000000002";
const UNCHANGED = "Session refreshed. No access was removed.";

afterEach(() => {
  cleanup();
  document.body.replaceChildren();
});

/** Lets any pending focus change (which follows a tick) run before asserting none happened. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

/** The element a forward Tab reaches next, in document order (no positive tabindex is used). */
function nextTabbable(from: Element) {
  return (
    [
      ...document.querySelectorAll<HTMLElement>(
        "a[href], button, input, select, textarea, summary, [tabindex]",
      ),
    ].find(
      (element) =>
        !(element as HTMLButtonElement).disabled &&
        element.tabIndex >= 0 &&
        !element.closest("details:not([open]) > :not(summary)") &&
        from.compareDocumentPosition(element) &
          Node.DOCUMENT_POSITION_FOLLOWING,
    ) ?? null
  );
}

const owner: OrganizationGrant = {
  organization_id: ORG,
  capabilities: ["registry:read", "registry:write"],
  access: "organization",
  product_ids: null,
};
const bookingReader: OrganizationGrant = {
  organization_id: ORG,
  capabilities: ["registry:read"],
  access: "products",
  product_ids: [BOOKING],
};
const otherOwner: OrganizationGrant = { ...owner, organization_id: OTHER };

/** Synthetic registry with a mutable session; the session read can be held or fail. */
function registry(grants: OrganizationGrant[]) {
  const session = {
    grants,
    hold: null as Promise<void> | null,
    fail: false,
    /** Holds the organization list that follows a session read; counts those reads. */
    organizationsHold: null as Promise<void> | null,
    organizationReads: 0,
  };
  const products = [
    { id: SHOP, key: "shop", name: "Synthetic Shop" },
    { id: BOOKING, key: "booking", name: "Synthetic Booking" },
  ];
  const reply = (value: unknown, status = 200) =>
    new Response(JSON.stringify(value), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  const failure = (code: string, status: number) =>
    reply(
      {
        error: {
          code,
          message: "Synthetic contract outcome",
          request_id: "synthetic-request",
          details: {},
        },
      },
      status,
    );
  const fetcher: typeof fetch = async (input) => {
    const url = new URL(String(input), "http://registry.invalid");
    if (url.pathname === "/api/v1/session") {
      if (session.hold) await session.hold;
      if (session.fail) return failure("unavailable", 503);
      return reply({ capabilities: [], organizations: session.grants });
    }
    const parts = url.pathname.split("/").filter(Boolean).slice(2);
    if (parts.length === 1) {
      session.organizationReads++;
      if (session.organizationsHold) await session.organizationsHold;
    }
    if (parts.length === 1)
      return reply({
        items: session.grants.map((grant) => ({
          organization_id: grant.organization_id,
          key: `org-${grant.organization_id.slice(-1)}`,
          display_name:
            grant.organization_id === ORG
              ? "Synthetic Organization"
              : "Other Organization",
          revision: 1,
        })),
        next_cursor: null,
      });
    const grant = session.grants.find(
      (item) => item.organization_id === parts[1],
    );
    if (!grant) return failure("not_found", 404);
    const visible = products.filter(
      (item) =>
        parts[1] === ORG &&
        (grant.access === "organization" ||
          grant.product_ids.includes(item.id)),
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
    if (!visible.some((item) => item.id === parts[3]))
      return failure("not_found", 404);
    if (parts.length === 4)
      return reply({
        organization_id: ORG,
        product_id: parts[3],
        key: "selected",
        display_name: "Selected",
        revision: 1,
      });
    return reply({ items: [], next_cursor: null });
  };
  return { fetcher, session };
}

/** Execution workspace with an open mission; focus is on the Refresh session button. */
async function openMission(
  grants: OrganizationGrant[],
  role: "owner" | "restricted",
) {
  const fixture = missionFixture({ role });
  const product = role === "owner" ? SHOP : BOOKING;
  fixture.add(product, "Focus check", "running");
  const wire = registry(grants);
  render(RegistryPanel, {
    client: new RegistryClient(wire.fetcher),
    missionClient: new MissionClient(fixture.fetcher),
    workspace: "execution",
  });
  const organization = await screen.findByRole("combobox", {
    name: "Organization",
  });
  await fireEvent.change(organization, { target: { value: ORG } });
  const productSelect = screen.getByRole("combobox", { name: "Product" });
  await waitFor(() => expect(productSelect).toBeEnabled());
  await fireEvent.change(productSelect, { target: { value: product } });
  await fireEvent.click(
    await screen.findByRole("button", { name: /Open Focus check/ }),
  );
  await screen.findByRole("heading", { name: "Mission: Focus check" });
  const refresh = screen.getByRole("button", { name: "Refresh session" });
  refresh.focus();
  return { fixture, wire, refresh };
}

/** The persistent registry status region that carries the access notice. */
const notice = () => document.getElementById("registry-notice")!;

/** Keyboard activation: Enter or Space on a focused native button dispatches click. */
async function activate(button: HTMLElement) {
  expect(button).toHaveFocus();
  await fireEvent.click(button);
}

it("keeps focus on Refresh session and announces no loss when grants are unchanged", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  let release = () => {};
  wire.session.hold = new Promise<void>((resolve) => (release = resolve));
  await activate(refresh);
  await screen.findByText("Loading session and organizations…");
  // The button is not removed while the session is read.
  expect(refresh).toBeInTheDocument();
  expect(refresh).toHaveFocus();
  release();

  await waitFor(() => expect(notice()).toHaveTextContent(UNCHANGED));
  expect(notice()).toHaveAttribute("role", "status");
  expect(refresh).toHaveFocus();
  expect(document.activeElement).not.toBe(document.body);
  expect(screen.queryByText(/Your access changed/)).toBeNull();
  // The next Tab reaches the organization selector of the fresh session.
  expect(nextTabbable(refresh)).toBe(
    screen.getByRole("combobox", { name: "Organization" }),
  );
});

it("does not report reordered grants or product IDs as a loss", async () => {
  const reader = {
    ...bookingReader,
    product_ids: [BOOKING, SHOP],
  } satisfies OrganizationGrant;
  const { wire, refresh } = await openMission([reader, otherOwner], "owner");
  wire.session.grants = [
    otherOwner,
    { ...reader, product_ids: [SHOP, BOOKING] },
  ];
  await activate(refresh);
  await waitFor(() => expect(notice()).toHaveTextContent(UNCHANGED));
  expect(refresh).toHaveFocus();
});

it("announces a revoked booking grant, erases the mission and keeps focus", async () => {
  const { fixture, wire, refresh } = await openMission(
    [bookingReader],
    "restricted",
  );
  wire.session.grants = [{ ...bookingReader, product_ids: [] }];
  fixture.role.value = "none";
  await activate(refresh);

  await waitFor(() =>
    expect(notice()).toHaveTextContent(
      "Your access changed. Removed: product access in 1 organization. The session was refreshed; select a product again.",
    ),
  );
  expect(refresh).toHaveFocus();
  expect(screen.queryByText("Focus check")).toBeNull();
  expect(screen.queryByText("Synthetic Booking")).toBeNull();
  expect(notice().textContent).not.toContain(BOOKING);
  expect(screen.getByRole("combobox", { name: "Organization" })).toHaveValue(
    "",
  );
});

it("announces a demoted owner's lost write and product access", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  wire.session.grants = [bookingReader];
  await activate(refresh);
  await waitFor(() =>
    expect(notice()).toHaveTextContent(
      "Removed: product access in 1 organization; write access in 1 organization.",
    ),
  );
  expect(refresh).toHaveFocus();
});

it("announces a removed membership and keeps focus on an empty session", async () => {
  const { fixture, wire, refresh } = await openMission([owner], "owner");
  wire.session.grants = [];
  fixture.role.value = "none";
  await activate(refresh);
  await waitFor(() =>
    expect(notice()).toHaveTextContent(
      "Removed: membership of 1 organization.",
    ),
  );
  expect(refresh).toHaveFocus();
  expect(
    screen.queryByRole("option", { name: "Synthetic Organization" }),
  ).toBeNull();
  // A second refresh of the same empty session reports nothing lost.
  await activate(refresh);
  await waitFor(() => expect(notice()).toHaveTextContent(UNCHANGED));
  expect(refresh).toHaveFocus();
});

it("keeps focus on Refresh session when the session cannot be read", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  wire.session.fail = true;
  await activate(refresh);
  await screen.findByRole("alert");
  expect(refresh).toHaveFocus();
  expect(notice()).toHaveTextContent("");
  expect(screen.queryByText("Focus check")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Organization" })).toBeNull();
  // The next successful refresh still compares with the session shown before.
  wire.session.fail = false;
  wire.session.grants = [];
  await activate(refresh);
  await waitFor(() =>
    expect(notice()).toHaveTextContent("membership of 1 organization"),
  );
  expect(refresh).toHaveFocus();
});

it("leaves focus where the user moved it while the session was read", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  wire.session.grants = [];
  let release = () => {};
  wire.session.hold = new Promise<void>((resolve) => (release = resolve));
  await activate(refresh);
  // Elsewhere in the shell, for example the workspace navigation.
  const elsewhere = document.createElement("button");
  elsewhere.textContent = "Elsewhere";
  document.body.append(elsewhere);
  elsewhere.focus();
  release();
  await waitFor(() =>
    expect(notice()).toHaveTextContent("membership of 1 organization"),
  );
  await settle();
  expect(elsewhere).toHaveFocus();
});

it("announces a loss once when a refresh is repeated while one is pending", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  let release = () => {};
  wire.session.hold = new Promise<void>((resolve) => (release = resolve));
  await activate(refresh);
  // The first read is held; the grants change and the user refreshes again.
  wire.session.grants = [bookingReader];
  await activate(refresh);
  release();
  // The superseded read announces nothing; the latest compares with the
  // session shown before the first refresh, not with the empty pending state.
  const demoted =
    "Your access changed. Removed: product access in 1 organization; write access in 1 organization. The session was refreshed; select a product again.";
  await waitFor(() => expect(notice()).toHaveTextContent(demoted));
  await settle();
  expect(notice().textContent).toBe(demoted);
  expect(refresh).toHaveFocus();
});

it("moves focus to Refresh session when a denied registry reload removes Refresh registry", async () => {
  const { wire } = await openMission([owner], "owner");
  const reload = screen.getByRole("button", { name: "Refresh registry" });
  reload.focus();
  wire.session.grants = [];
  await fireEvent.click(reload);
  const refresh = screen.getByRole("button", { name: "Refresh session" });
  await waitFor(() => expect(refresh).toHaveFocus());
  expect(screen.queryByRole("button", { name: "Refresh registry" })).toBeNull();
  expect(screen.getByRole("alert")).toBeInTheDocument();
});

it("does not take a session still being read as the baseline of a repeated refresh", async () => {
  const { wire, refresh } = await openMission([owner], "owner");
  wire.session.grants = [bookingReader];
  let release = () => {};
  wire.session.organizationsHold = new Promise<void>(
    (resolve) => (release = resolve),
  );
  const reads = wire.session.organizationReads;
  await activate(refresh);
  // The changed session has been read; its organization list is held.
  await waitFor(() => expect(wire.session.organizationReads).toBe(reads + 1));
  await activate(refresh);
  await waitFor(() => expect(wire.session.organizationReads).toBe(reads + 2));
  release();
  const demoted =
    "Your access changed. Removed: product access in 1 organization; write access in 1 organization. The session was refreshed; select a product again.";
  await waitFor(() => expect(notice()).toHaveTextContent(demoted));
  await settle();
  expect(notice().textContent).toBe(demoted);
  expect(refresh).toHaveFocus();
});

it("reports a neutral success when no session was shown before", async () => {
  const wire = registry([owner]);
  wire.session.fail = true;
  render(RegistryPanel, {
    client: new RegistryClient(wire.fetcher),
    missionClient: new MissionClient(missionFixture().fetcher),
    workspace: "execution",
  });
  await screen.findByRole("alert");
  const refresh = screen.getByRole("button", { name: "Refresh session" });
  refresh.focus();
  wire.session.fail = false;
  await activate(refresh);
  await waitFor(() => expect(notice()).toHaveTextContent("Session refreshed."));
  expect(notice().textContent).toBe("Session refreshed.");
  expect(refresh).toHaveFocus();
});
