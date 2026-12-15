import { expect, it, vi } from "vitest";
import { RegistryClient, RegistryError } from "./client";

const organization = "00000000-0000-4000-8000-000000000001";
const other = "00000000-0000-4000-8000-000000000002";
const product = "00000000-0000-4000-8000-000000000101";
const record = {
  organization_id: organization,
  product_id: product,
  key: "shop",
  display_name: "Synthetic Shop",
  revision: 1,
};

it("counts Unicode display-name characters consistently with the Python contract", async () => {
  const body = { ...record, display_name: "😀".repeat(120) };
  const client = new RegistryClient(
    vi.fn().mockResolvedValue(new Response(JSON.stringify(body))),
  );
  expect((await client.product(organization, product)).display_name).toBe(
    body.display_name,
  );
});

it("uses scoped routes, cancellation and explicit revision commands", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValue(new Response(JSON.stringify(record)));
  const client = new RegistryClient(fetcher);
  const controller = new AbortController();
  await client.rename(
    "products",
    organization,
    product,
    product,
    { display_name: "Synthetic Shop", expected_revision: 1 },
    controller.signal,
  );
  expect(fetcher).toHaveBeenCalledWith(
    `/api/v1/organizations/${organization}/products/${product}`,
    expect.objectContaining({
      method: "PATCH",
      signal: controller.signal,
      credentials: "same-origin",
      body: JSON.stringify({
        display_name: "Synthetic Shop",
        expected_revision: 1,
      }),
    }),
  );
});

it.each([
  null,
  {},
  { ...record, organization_id: other },
  { ...record, revision: true },
  { ...record, product_id: "not-an-id" },
])("rejects malformed or foreign product responses: %j", async (body) => {
  const client = new RegistryClient(
    vi.fn().mockResolvedValue(new Response(JSON.stringify(body))),
  );
  await expect(client.product(organization, product)).rejects.toMatchObject({
    code: "invalid_response",
  });
});

it("accepts additive output fields and encoded opaque pagination", async () => {
  const fetcher = vi.fn().mockResolvedValue(
    new Response(
      JSON.stringify({
        items: [{ ...record, future: true }],
        next_cursor: null,
      }),
    ),
  );
  const result = await new RegistryClient(fetcher).list(
    "products",
    organization,
    "",
    "a&b/?",
  );
  expect(result.items[0].display_name).toBe("Synthetic Shop");
  expect(fetcher.mock.calls[0][0]).toContain("cursor=a%26b%2F%3F");
});

it("parses safe field errors and never displays arbitrary server messages", async () => {
  const client = new RegistryClient(
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "invalid_input",
            message: "private server message",
            request_id: "synthetic-request",
            details: {
              fields: [{ path: "/display_name", reason: "required" }],
            },
          },
        }),
        { status: 422 },
      ),
    ),
  );
  await expect(client.session()).rejects.toMatchObject({
    code: "invalid_input",
    fields: [{ path: "/display_name", reason: "required" }],
  });
  expect(new RegistryError("unavailable").message).not.toContain("private");
});

it.each([401, 403, 404, 409, 422, 503])(
  "handles HTTP %i with non-contract bodies safely",
  async (status) => {
    const client = new RegistryClient(
      vi
        .fn()
        .mockResolvedValue(new Response("<h1>Proxy failure</h1>", { status })),
    );
    await expect(client.session()).rejects.toBeInstanceOf(RegistryError);
  },
);

it("keeps organization pagination independent from a selected organization", async () => {
  const fetcher = vi.fn().mockResolvedValue(
    new Response(
      JSON.stringify({
        items: [
          {
            organization_id: other,
            key: "other",
            display_name: "Other Studio",
            revision: 1,
          },
        ],
        next_cursor: null,
      }),
    ),
  );
  expect(
    (await new RegistryClient(fetcher).list("organizations", organization))
      .items[0].organization_id,
  ).toBe(other);
});

it("rejects foreign history and mismatched payload discriminators", async () => {
  const event = {
    schema_version: 1,
    event_id: other,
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
  };
  for (const bad of [
    { ...event, organization_id: other },
    { ...event, product_id: other },
    { ...event, event_type: "registry.environment_renamed" },
    { ...event, recorded_at: "2026-01-01T12:00:00+02:00" },
    { ...event, payload: { action: "renamed", display_name: "Wrong" } },
  ]) {
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ items: [bad], next_cursor: null })),
      );
    await expect(
      new RegistryClient(fetcher).history(organization, product),
    ).rejects.toMatchObject({ code: "invalid_response" });
  }
});

it("parses product-restricted grants and rejects ambiguous ones", async () => {
  const organization = "00000000-0000-4000-8000-000000000001";
  const product = "00000000-0000-4000-8000-000000000101";
  const respond = (grant: Record<string, unknown>) =>
    new RegistryClient(
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            capabilities: [],
            organizations: [{ organization_id: organization, ...grant }],
          }),
        ),
      ),
    ).session();
  await expect(
    respond({
      capabilities: ["registry:read"],
      access: "products",
      product_ids: [product],
    }),
  ).resolves.toMatchObject({
    organizations: [{ access: "products", product_ids: [product] }],
  });
  await expect(
    respond({
      capabilities: ["registry:read"],
      access: "products",
      product_ids: [],
    }),
  ).resolves.toMatchObject({ organizations: [{ product_ids: [] }] });
  for (const grant of [
    { capabilities: ["registry:read"] },
    { capabilities: ["registry:read"], access: "products", product_ids: null },
    {
      capabilities: ["registry:read"],
      access: "organization",
      product_ids: [],
    },
    {
      capabilities: ["registry:read", "registry:write"],
      access: "products",
      product_ids: [product],
    },
    { capabilities: ["registry:read"], access: "products", product_ids: ["x"] },
  ])
    await expect(respond(grant)).rejects.toMatchObject({
      code: "invalid_response",
    });
});
