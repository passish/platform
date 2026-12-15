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
import MissionPanel from "./MissionPanel.svelte";
import { MissionClient } from "./client";
import { BOOKING, ENV, ORG, SHOP, missionFixture } from "./testing/fixture";

afterEach(cleanup);
const semantic = async (container: Element) =>
  (
    await axe.run(container, {
      rules: { "color-contrast": { enabled: false } },
    })
  ).violations;
function mount(options: Parameters<typeof missionFixture>[0] = {}, props = {}) {
  const fixture = missionFixture(options);
  const client = new MissionClient(fixture.fetcher);
  const view = (more = {}) => ({
    client,
    organizationId: ORG,
    productId: SHOP,
    canWrite: options.role !== "reader",
    workspace: "execution",
    ...props,
    ...more,
  });
  return { fixture, client, view };
}

it("opens a mission by keyboard, shows the graph with a list equivalent and records an approval", async () => {
  const { fixture, view } = mount();
  const mission = fixture.add(
    SHOP,
    "Checkout regression r7",
    "awaiting_approval",
  );
  const { container } = render(MissionPanel, view());
  const open = await screen.findByRole("button", {
    name: /Open Checkout regression r7/,
  });
  open.focus();
  await fireEvent.click(open);
  const title = await screen.findByRole("heading", {
    name: "Mission: Checkout regression r7",
  });
  await waitFor(() => expect(title).toHaveFocus());
  expect(
    screen.getByRole("img", { name: /3 tasks and 2 dependencies/ }),
  ).toBeInTheDocument();
  const table = screen.getByRole("table", {
    name: /Tasks for plan revision 1/,
  });
  expect(within(table).getAllByRole("row")).toHaveLength(4);
  expect(
    within(table).getByRole("rowheader", { name: "order" }).closest("tr"),
  ).toHaveTextContent("seed");
  expect(
    screen.getByRole("region", { name: "Plan graph, scrollable" }),
  ).toHaveAttribute("tabindex", "0");
  expect(
    screen.getByText(/Status only: no evidence artifacts are stored yet/),
  ).toBeVisible();
  expect(await screen.findByText(/Revision 3: submit plan/)).toBeVisible();
  expect(await semantic(container)).toEqual([]);

  const approve = screen.getByRole("form", {
    name: /Approval decision for plan revision 1/,
  });
  expect(
    within(approve).getByRole("checkbox", { name: "submit_order" }),
  ).toBeChecked();
  await fireEvent.submit(approve);
  await waitFor(() =>
    expect(
      screen.getAllByText(/Mission is queued at revision 4/)[0],
    ).toHaveAttribute("role", "status"),
  );
  expect(screen.getByText("queued", { selector: "dd" })).toBeVisible();
  expect(title).toHaveFocus();
  expect(fixture.missions[0].state).toMatchObject({
    state: "queued",
    authorized_plan: 1,
  });
  expect(
    fixture.requests.find((r) => r.path.endsWith("/approve"))?.body,
  ).toMatchObject({
    expected_revision: 3,
    plan_revision: 1,
    permitted_actions: ["submit_order"],
  });
  expect(mission.state.revision).toBe(4);
});

it("explains unconfigured recovery and unknown effects without fabricating an outcome", async () => {
  const { fixture, view } = mount();
  fixture.add(SHOP, "Interrupted order", "recovering", {
    seed: "completed",
    order: "uncertain",
  });
  render(MissionPanel, view());
  await fireEvent.click(
    await screen.findByRole("button", { name: /Open Interrupted order/ }),
  );
  await screen.findByRole("heading", { name: "Mission: Interrupted order" });
  expect(screen.getByText("yes")).toBeVisible();
  expect(screen.getByText("No recovery rounds are recorded.")).toBeVisible();
  await fireEvent.click(
    screen.getByRole("button", { name: "Reconcile 1 uncertain assignment" }),
  );
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("no recovery target is configured");
  expect(alert).not.toHaveTextContent(
    /outcome is unknown|reuses the same request key/,
  );
  await waitFor(() => expect(alert).toHaveFocus());
  expect(fixture.missions[0].rounds).toHaveLength(0);
  expect(fixture.missions[0].state.state).toBe("recovering");
});

it("shows recovery rounds settled from target evidence when a target is configured", async () => {
  const { fixture, view } = mount({ recovery: true });
  fixture.add(SHOP, "Interrupted order", "recovering", { order: "uncertain" });
  render(MissionPanel, view());
  await fireEvent.click(
    await screen.findByRole("button", { name: /Open Interrupted order/ }),
  );
  await fireEvent.click(
    await screen.findByRole("button", {
      name: "Reconcile 1 uncertain assignment",
    }),
  );
  const rounds = await screen.findByRole("table", { name: /Recovery rounds/ });
  expect(rounds).toHaveTextContent("target fenced");
  expect(rounds).toHaveTextContent("completed");
  expect(
    fixture.requests.find((r) => r.path.endsWith("/reconcile"))?.body,
  ).toEqual({
    request_key: expect.stringMatching(/^reconcile-/),
    expected_revision: 3,
  });
});

it("offers readers no controls and erases mission state when the product changes", async () => {
  const { fixture, view } = mount({ role: "reader" });
  fixture.add(SHOP, "Shop work", "running");
  fixture.add(BOOKING, "Booking work", "queued");
  const { rerender } = render(MissionPanel, view());
  await fireEvent.click(
    await screen.findByRole("button", { name: /Open Shop work/ }),
  );
  await screen.findByRole("heading", { name: "Mission: Shop work" });
  expect(screen.getByText(/Read-only access. Owners pause/)).toBeVisible();
  expect(screen.queryByRole("button", { name: /Pause mission/ })).toBeNull();
  expect(screen.queryByRole("form", { name: /Preview and create/ })).toBeNull();
  await rerender(view({ productId: BOOKING }));
  await screen.findByRole("button", { name: /Open Booking work/ });
  expect(screen.queryByText("Shop work")).toBeNull();
  expect(
    screen.queryByRole("heading", { name: /Mission: Shop work/ }),
  ).toBeNull();
});

it("previews before creating, keeps input on field errors and focuses the invalid field", async () => {
  const { fixture, view } = mount();
  render(MissionPanel, view());
  const form = await screen.findByRole("form", {
    name: "Preview and create a mission",
  });
  const create = within(form).getByRole("button", { name: "Create mission" });
  expect(create).toBeDisabled();
  await fireEvent.input(within(form).getByLabelText("Target revision"), {
    target: { value: "r7" },
  });
  await fireEvent.submit(form);
  const objective = within(form).getByLabelText("Objective");
  await waitFor(() => expect(objective).toHaveFocus());
  expect(objective).toHaveAttribute("aria-invalid", "true");
  expect(within(form).getByRole("alert")).toHaveTextContent(
    "/work/objective: required",
  );
  expect(within(form).getByLabelText("Target revision")).toHaveValue("r7");
  await fireEvent.input(objective, {
    target: { value: "Checkout regression" },
  });
  await screen.findByRole("option", { name: new RegExp(ENV) });
  await fireEvent.change(within(form).getByLabelText("Environment"), {
    target: { value: ENV },
  });
  await fireEvent.submit(form);
  const result = await screen.findByRole("region", {
    name: "Preview result (nothing admitted)",
  });
  await waitFor(() => expect(result).toHaveFocus());
  expect(result).toHaveTextContent("No blocked prerequisites");
  expect(fixture.missions).toHaveLength(0);
  await fireEvent.input(
    within(form).getByLabelText("Actions (comma separated)"),
    { target: { value: "submit_order" } },
  );
  expect(create).toBeDisabled();
  await fireEvent.submit(form);
  await waitFor(() => expect(create).toBeEnabled());
  await fireEvent.click(create);
  await screen.findByRole("heading", { name: "Mission: Checkout regression" });
  expect(fixture.missions).toHaveLength(1);
  expect(screen.getByText(/No plan has been submitted/)).toBeVisible();
  // The finished creation releases the busy state: writes stay available.
  await waitFor(() =>
    expect(
      within(
        screen.getByRole("form", { name: "Preview and create a mission" }),
      ).getByRole("button", { name: "Preview (dry run)" }),
    ).toBeEnabled(),
  );
  expect(screen.getByRole("button", { name: "Cancel mission" })).toBeEnabled();
});

it("explains that cancel stops one mission while revoking a policy can cancel missions", async () => {
  const { fixture, view } = mount();
  const mission = fixture.add(SHOP, "Policy work", "running");
  render(MissionPanel, view());
  await fireEvent.click(
    await screen.findByRole("button", { name: /Open Policy work/ }),
  );
  await screen.findByRole("heading", { name: "Mission: Policy work" });
  const guidance = screen.getByText(/Cancelling stops this mission only/);
  expect(guidance).toBeVisible();
  expect(guidance).toHaveTextContent(
    /Cancelling stops this mission only and leaves its policy unchanged\./,
  );
  expect(guidance).toHaveTextContent(
    /suspending a policy stops new occurrences and leaves existing missions unchanged/,
  );
  expect(guidance).toHaveTextContent(
    /revoking it cancels missions that no remaining origin authorizes/,
  );
  expect(guidance).not.toHaveTextContent(/never cancel/);
  expect(mission.state.state).toBe("running");
});

it("separates pausing a policy from cancelling missions", async () => {
  const { fixture, view } = mount({}, { workspace: "administration" });
  fixture.addPolicy(SHOP, "release-check", "enabled");
  const running = fixture.add(SHOP, "Policy work", "running");
  const { container } = render(MissionPanel, view());
  expect(
    await screen.findByText(/Suspending a policy pauses it/),
  ).toBeVisible();
  await fireEvent.click(
    await screen.findByRole("button", {
      name: "Pause (suspend) release-check",
    }),
  );
  await waitFor(() =>
    expect(fixture.policies.get("release-check")).toMatchObject({
      status: "suspended",
      version: 2,
    }),
  );
  const item = await screen.findByText(/control version 2/);
  expect(item).toBeVisible();
  await waitFor(() =>
    expect(
      screen.getAllByText(
        /suspended at control version 2. Existing missions keep their state/,
      )[0],
    ).toHaveAttribute("role", "status"),
  );
  expect(running.state.state).toBe("running");
  expect(
    screen.getByRole("button", { name: "Revoke release-check" }),
  ).toBeDisabled();
  expect(await semantic(container)).toEqual([]);
});

it("reports a stale policy version, keeps nothing applied and asks for a new decision", async () => {
  const { fixture, view } = mount({}, { workspace: "administration" });
  fixture.addPolicy(SHOP, "release-check", "enabled");
  render(MissionPanel, view());
  const pause = await screen.findByRole("button", {
    name: "Pause (suspend) release-check",
  });
  const policy = fixture.policies.get("release-check")!;
  fixture.policies.set("release-check", {
    ...policy,
    status: "disabled",
    version: 5,
  });
  await fireEvent.click(pause);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("now disabled at control version 5");
  await waitFor(() => expect(alert).toHaveFocus());
  expect(fixture.policies.get("release-check")).toMatchObject({
    status: "disabled",
    version: 5,
  });
});

it("shows unknown worker liveness and unconfigured budgets as unavailable data", async () => {
  const { view } = mount({}, { workspace: "operations" });
  const { container } = render(MissionPanel, view());
  const table = await screen.findByRole("table", {
    name: "Registered workers",
  });
  expect(table).toHaveTextContent("unknown (not tracked)");
  expect(
    screen.getByText(
      /Not available from this deployment: worker liveness untracked/,
    ),
  ).toBeVisible();
  expect(screen.getByText(/product budget: not configured/)).toBeVisible();
  expect(await semantic(container)).toEqual([]);
});

it("tells a product-restricted reader that the organization budget is withheld", async () => {
  const { view } = mount(
    { role: "restricted" },
    { workspace: "operations", canWrite: false },
  );
  const { container } = render(MissionPanel, view());
  expect(
    await screen.findByText(/Organization budget: not shown/),
  ).toBeVisible();
  expect(screen.queryByText(/organization budget: not configured/)).toBeNull();
  expect(await semantic(container)).toEqual([]);
});

it("asks for a product before showing any mission data", () => {
  const { view } = mount({}, { productId: "" });
  render(MissionPanel, view());
  expect(
    screen.getByText(/Select an organization and product in Overview/),
  ).toBeVisible();
});
