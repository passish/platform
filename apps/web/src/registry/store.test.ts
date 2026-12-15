import { expect, it, vi } from "vitest";
import { RegistryClient, RegistryError } from "./client";
import { RegistryStore } from "./store.svelte";

const a = "00000000-0000-4000-8000-000000000001";
const b = "00000000-0000-4000-8000-000000000002";
const p = "00000000-0000-4000-8000-000000000101";
const dto = (organization_id = a, display_name = "Current") => ({
  organization_id,
  product_id: p,
  key: "shop",
  display_name,
  revision: 1,
});
const page = (items: ReturnType<typeof dto>[] = []) => ({
  items,
  next_cursor: null,
});
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function setup() {
  const client = new RegistryClient();
  vi.spyOn(client, "session").mockResolvedValue({
    capabilities: [],
    organizations: [a, b].map((organization_id) => ({
      organization_id,
      capabilities: ["registry:read", "registry:write"],
      access: "organization" as const,
      product_ids: null,
    })),
  });
  vi.spyOn(client, "list").mockResolvedValue(page());
  vi.spyOn(client, "history").mockResolvedValue({
    items: [],
    next_cursor: null,
  });
  return { client, store: new RegistryStore(client) };
}

it("discards a late A read after A-B-A even if abort is ignored", async () => {
  const abort = vi
    .spyOn(AbortController.prototype, "abort")
    .mockImplementation(() => {});
  try {
    const { client, store } = setup();
    await store.connect();
    const old = deferred<ReturnType<typeof page>>();
    vi.mocked(client.list)
      .mockImplementationOnce(() => old.promise)
      .mockResolvedValueOnce(page([dto(b, "B")]))
      .mockResolvedValueOnce(page([dto(a, "New A")]));
    const first = store.selectOrganization(a);
    await store.selectOrganization(b);
    await store.selectOrganization(a);
    old.resolve(page([dto(a, "Old A")]));
    await first;
    expect(store.products.items[0].display_name).toBe("New A");
    expect(store.organizationId).toBe(a);
  } finally {
    abort.mockRestore();
  }
});

it.each(["success", "error"])(
  "discards late mutation %s after A-B-A",
  async (result) => {
    const { client, store } = setup();
    await store.connect();
    await store.selectOrganization(a);
    const old = deferred<ReturnType<typeof dto>>();
    vi.spyOn(client, "register").mockImplementation(() => old.promise);
    const save = store.save("products", { key: "shop", display_name: "Old" });
    await store.selectOrganization(b);
    await store.selectOrganization(a);
    const newer = deferred<ReturnType<typeof dto>>();
    vi.mocked(client.register).mockImplementation(() => newer.promise);
    const latest = store.save("products", { key: "new", display_name: "New" });
    if (result === "success") old.resolve(dto(a, "Old"));
    else old.reject(new RegistryError("stale_revision"));
    expect(await save).toEqual({ status: "discarded" });
    expect(store.mutationPending).toBe(true);
    expect(store.notice).toBe("");
    newer.resolve(dto(a, "New"));
    expect((await latest).status).toBe("saved");
  },
);

it("clears old product details immediately and suppresses disposed principal callbacks", async () => {
  const { client, store } = setup();
  await store.connect();
  await store.selectOrganization(a);
  store.products = page([dto()]);
  const history = deferred<{ items: []; next_cursor: null }>();
  vi.mocked(client.history).mockImplementation(() => history.promise);
  const load = store.selectProduct(p);
  store.dispose();
  history.resolve({ items: [], next_cursor: null });
  await load;
  expect(store.history.items).toEqual([]);
  expect(store.productId).toBe("");
});

it("refreshes authority on denied mutations without trusting stale capabilities", async () => {
  const { client, store } = setup();
  await store.connect();
  await store.selectOrganization(a);
  vi.spyOn(client, "register").mockRejectedValue(
    new RegistryError("forbidden"),
  );
  vi.mocked(client.session).mockResolvedValue({
    capabilities: [],
    organizations: [],
  });
  expect(
    (await store.save("products", { key: "shop", display_name: "Shop" }))
      .status,
  ).toBe("discarded");
  expect(store.organizationId).toBe("");
  expect(store.session?.organizations).toEqual([]);
});

it("rejects old product history on rapid product A-B-A changes", async () => {
  const { client, store } = setup();
  await store.connect();
  await store.selectOrganization(a);
  const second = "00000000-0000-4000-8000-000000000102";
  store.products = {
    items: [dto(), { ...dto(), product_id: second }],
    next_cursor: null,
  };
  const old = deferred<{ items: []; next_cursor: null }>();
  vi.mocked(client.history).mockImplementationOnce(() => old.promise);
  const first = store.selectProduct(p);
  await store.selectProduct(second);
  await store.selectProduct(p);
  expect(store.detailsStatus).toBe("ready");
  old.reject(new RegistryError("unavailable"));
  await first;
  expect(store.error).toBeNull();
  expect(store.detailsStatus).toBe("ready");
});

it("deduplicates history pages and rejects a repeated next cursor", async () => {
  const { client, store } = setup();
  await store.connect();
  await store.selectOrganization(a);
  store.products = page([dto()]);
  await store.selectProduct(p);
  store.history = { items: [], next_cursor: "cursor" };
  vi.mocked(client.history).mockResolvedValue({
    items: [],
    next_cursor: "cursor",
  });
  await store.more("history");
  expect(store.error?.code).toBe("invalid_response");
  expect(store.morePending).toBe(false);
});

it("uses the explicitly fetched revision when a list snapshot is older", async () => {
  const { client, store } = setup();
  await store.connect();
  await store.selectOrganization(a);
  store.products = page([dto()]);
  await store.selectProduct(p);
  vi.mocked(client.list).mockResolvedValue(page([{ ...dto(), revision: 2 }]));
  vi.spyOn(client, "product").mockResolvedValue({ ...dto(), revision: 3 });
  await store.reload();
  expect(store.product?.revision).toBe(3);
});

const q = "00000000-0000-4000-8000-000000000102";
function restricted(products: string[]) {
  const client = new RegistryClient();
  vi.spyOn(client, "session").mockResolvedValue({
    capabilities: [],
    organizations: [
      {
        organization_id: a,
        capabilities: ["registry:read"],
        access: "products",
        product_ids: products,
      },
    ],
  });
  vi.spyOn(client, "history").mockResolvedValue({
    items: [],
    next_cursor: null,
  });
  return { client, store: new RegistryStore(client) };
}

it("refuses a product listing outside a restricted grant", async () => {
  const { client, store } = restricted([p]);
  vi.mocked((client.list = vi.fn()))
    .mockResolvedValueOnce(page([dto(a)]))
    .mockResolvedValueOnce(page([dto(a), { ...dto(a), product_id: q }]));
  await store.connect();
  await store.selectOrganization(a);
  expect(store.products.items).toHaveLength(0);
  expect(store.error?.code).toBe("invalid_response");
  expect(store.canWrite).toBe(false);
});

it("erases a revoked product and reads a fresh session", async () => {
  const { client, store } = restricted([p]);
  const list = vi
    .spyOn(client, "list")
    .mockImplementation(async (kind) =>
      kind === "organizations" || kind === "products" ? page([dto(a)]) : page(),
    );
  await store.connect();
  await store.selectOrganization(a);
  await store.selectProduct(p);
  expect(store.detailsStatus).toBe("ready");
  // The grant is revoked between reads: the server now hides the product.
  vi.mocked(client.session).mockResolvedValue({
    capabilities: [],
    organizations: [
      {
        organization_id: a,
        capabilities: ["registry:read"],
        access: "products",
        product_ids: [],
      },
    ],
  });
  list.mockImplementation(async (kind) => {
    if (kind === "organizations") return page([dto(a)]);
    throw new RegistryError("not_found");
  });
  await store.reload();
  expect(client.session).toHaveBeenCalledTimes(2);
  expect(store.organizationId).toBe("");
  expect(store.productId).toBe("");
  expect(store.products.items).toHaveLength(0);
  expect(store.systems.items).toHaveLength(0);
  expect(store.session?.organizations[0]?.product_ids).toEqual([]);
});

it("refreshes the session when the mission workspace loses scope", async () => {
  const { client, store } = restricted([p]);
  vi.spyOn(client, "list").mockResolvedValue(page([dto(a)]));
  await store.connect();
  await store.selectOrganization(a);
  await store.selectProduct(p);
  await store.scopeLost();
  expect(client.session).toHaveBeenCalledTimes(2);
  expect(store.productId).toBe("");
  expect(store.notice).toMatch(/access changed/);
});
