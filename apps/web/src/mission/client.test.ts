import { expect, it } from "vitest";
import { MissionClient, MissionError, parseError } from "./client";
import { BOOKING, ORG, SHOP, missionFixture } from "./testing/fixture";

const shop = { organization: ORG, product: SHOP };
const reply = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const failing = async (promise: Promise<unknown>) => {
  try {
    await promise;
  } catch (error) {
    return error as MissionError;
  }
  throw new Error("expected a failure");
};

it("rejects a mission from another product or organization", async () => {
  const fixture = missionFixture();
  const booking = fixture.add(BOOKING, "Booking", "running");
  const view = fixture.view(booking);
  const client = new MissionClient(async () => reply(view));
  const error = await failing(client.get(shop, booking.id));
  expect(error.code).toBe("invalid_response");
  const foreign = new MissionClient(async () =>
    reply({
      ...view,
      mission: { ...view.mission, organization_id: BOOKING },
    }),
  );
  expect(
    (
      await failing(
        foreign.get({ organization: ORG, product: BOOKING }, booking.id),
      )
    ).code,
  ).toBe("invalid_response");
  const swapped = new MissionClient(async () => reply(view));
  expect(
    (
      await failing(
        swapped.get(
          { organization: ORG, product: BOOKING },
          fixture.add(BOOKING, "Other", "queued").id,
        ),
      )
    ).code,
  ).toBe("invalid_response");
});

it("rejects malformed graphs, histories and non-UTC times", async () => {
  const fixture = missionFixture();
  const mission = fixture.add(SHOP, "Shop", "running");
  const view = fixture.view(mission);
  const dangling = { ...view, tasks: [{ ...view.tasks[0], after: ["ghost"] }] };
  expect(
    (
      await failing(
        new MissionClient(async () => reply(dangling)).get(shop, mission.id),
      )
    ).code,
  ).toBe("invalid_response");
  const local = structuredClone(view);
  local.mission.state.created_at = "2026-12-15T11:00:00+02:00";
  expect(
    (
      await failing(
        new MissionClient(async () => reply(local)).get(shop, mission.id),
      )
    ).code,
  ).toBe("invalid_response");
  const unordered = new MissionClient(async () =>
    reply({ items: [...mission.history].reverse(), next_after_revision: null }),
  );
  expect((await failing(unordered.history(shop, mission.id))).code).toBe(
    "invalid_response",
  );
});

it("maps only the stable error vocabulary and never copies server text", () => {
  const body = (code: string, details: unknown = {}) => ({
    error: { code, message: "<b>server text</b>", details, request_id: "r" },
  });
  const stale = parseError(
    body("stale_revision", {
      reason: "stale_revision",
      detail: "secret detail",
    }),
    409,
  );
  expect(stale.code).toBe("stale_revision");
  expect(stale.message).not.toMatch(/server text|secret/);
  expect(parseError(body("stale_revision"), 422).code).toBe("invalid_response");
  expect(parseError(body("made_up"), 409).code).toBe("invalid_response");
  expect(parseError(null, 503).code).toBe("unavailable");
  const unavailable = parseError(
    body("unavailable", {
      retryable: false,
      reason: "recovery_target_unconfigured",
    }),
    503,
  );
  expect(unavailable).toMatchObject({
    reason: "recovery_target_unconfigured",
    retryable: false,
    ambiguous: false,
  });
  expect(unavailable.message).toMatch(/not configured/);
  expect(
    parseError(body("unavailable", { retryable: true }), 503).ambiguous,
  ).toBe(true);
  const invalid = parseError(
    body("invalid_input", {
      fields: [{ path: "/work/objective", reason: "required", detail: "x" }],
    }),
    422,
  );
  expect(invalid.fields).toEqual([
    { path: "/work/objective", reason: "required" },
  ]);
  expect(
    parseError(
      body("invalid_input", { fields: [{ path: "work", reason: "required" }] }),
      422,
    ).code,
  ).toBe("invalid_response");
  expect(parseError(body("rejected", { reason: "<script>" }), 409).reason).toBe(
    "",
  );
});

it("sends only the key and revision to reconcile and the control version to policies", async () => {
  const bodies: unknown[] = [];
  const fixture = missionFixture({ recovery: true });
  const mission = fixture.add(SHOP, "Shop", "recovering", {
    order: "uncertain",
  });
  fixture.addPolicy(SHOP, "release-check", "enabled");
  const client = new MissionClient(async (input, init) => {
    if (init?.body) bodies.push(JSON.parse(String(init.body)));
    return fixture.fetcher(input, init);
  });
  await client.reconcile(shop, mission.id, {
    request_key: "settle-1",
    expected_revision: 3,
    result: "present",
    proof: "target_fenced",
  } as never);
  await client.setPolicyStatus(shop, "release-check", {
    request_key: "pause-1",
    expected_version: 1,
    status: "suspended",
  });
  expect(bodies).toEqual([
    { request_key: "settle-1", expected_revision: 3 },
    { request_key: "pause-1", expected_version: 1, status: "suspended" },
  ]);
  expect(fixture.policies.get("release-check")).toMatchObject({
    revision: 1,
    version: 2,
  });
});

it("treats network failures as ambiguous and invalid scope identifiers as not found", async () => {
  const client = new MissionClient(async () => {
    throw new TypeError("network");
  });
  const error = await failing(client.status(shop));
  expect(error.code).toBe("unavailable");
  expect(error.ambiguous).toBe(true);
  expect((await failing(client.get(shop, "../x"))).code).toBe("not_found");
  expect(
    (await failing(new MissionClient(async () => reply({}, 201)).status(shop)))
      .code,
  ).toBe("invalid_response");
});
