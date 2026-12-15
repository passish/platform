// Test-only wire simulator. No application entry imports this module.
import type { HistoryDto, Kind, RecordDto } from "../client";

export function registryFixture() {
  let sequence = 1;
  const id = () =>
    `00000000-0000-4000-8000-${String(sequence++).padStart(12, "0")}`;
  const organizations: RecordDto[] = [];
  const records = new Map<string, RecordDto[]>();
  const history: HistoryDto[] = [];
  const requests: { method: string; path: string }[] = [];
  const reply = (value: unknown, status = 200) =>
    new Response(JSON.stringify(value), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  const failure = (code: string, status: number, details = {}) =>
    reply(
      {
        error: {
          code,
          message: "Synthetic contract outcome",
          request_id: "synthetic-request",
          details,
        },
      },
      status,
    );
  const fetcher: typeof fetch = async (input, init) => {
    const url = new URL(String(input), "http://registry.invalid");
    const method = init?.method ?? "GET";
    requests.push({ method, path: url.pathname });
    if (url.pathname === "/api/v1/session")
      return reply({
        capabilities: ["platform:organizations:create"],
        organizations: organizations.map((item) => ({
          organization_id: item.organization_id,
          capabilities: ["registry:read", "registry:write"],
          access: "organization",
          product_ids: null,
        })),
      });
    const parts = url.pathname.split("/").filter(Boolean).slice(2);
    if (parts[0] !== "organizations") return failure("not_found", 404);
    const organization = parts[1] ?? "",
      product = parts[3] ?? "";
    if (
      organization &&
      !organizations.some((item) => item.organization_id === organization)
    )
      return failure("not_found", 404);
    const kind = (
      parts.length <= 2
        ? "organizations"
        : parts.length <= 4
          ? "products"
          : parts[4]
    ) as Kind | "history";
    if (kind === "history")
      return reply({
        items: history.filter(
          (item) =>
            item.organization_id === organization &&
            item.product_id === product,
        ),
        next_cursor: null,
      });
    if (
      !["organizations", "products", "systems", "environments"].includes(kind)
    )
      return failure("not_found", 404);
    const scope =
      kind === "products"
        ? `${organization}/products`
        : `${organization}/${product}/${kind}`;
    let rows = kind === "organizations" ? organizations : records.get(scope);
    if (!rows) {
      rows = [];
      records.set(scope, rows);
    }
    const entityId = kind === "products" ? parts[3] : parts[5];
    const identity = (item: RecordDto) =>
      kind === "organizations"
        ? item.organization_id
        : kind === "products"
          ? item.product_id
          : kind === "systems"
            ? item.system_id
            : item.environment_id;
    if (method === "GET") {
      if (entityId) {
        const found = rows.find((item) => identity(item) === entityId);
        return found ? reply(found) : failure("not_found", 404);
      }
      return reply({ items: rows, next_cursor: null });
    }
    const body = JSON.parse(String(init?.body)) as {
      key: string;
      display_name: string;
      expected_revision: number;
    };
    let record: RecordDto;
    let oldName = "";
    if (method === "POST") {
      const duplicate = rows.find((item) => item.key === body.key);
      if (duplicate)
        return failure("duplicate_key", 409, {
          existing_id: identity(duplicate),
        });
      record = {
        organization_id: organization || id(),
        key: body.key,
        display_name: body.display_name,
        revision: 1,
      };
      if (kind === "products") record.product_id = id();
      if (kind === "systems" || kind === "environments") {
        record.product_id = product;
        if (kind === "systems") record.system_id = id();
        else record.environment_id = id();
      }
      rows.push(record);
    } else if (method === "PATCH") {
      const found = rows.find((item) => identity(item) === entityId);
      if (!found) return failure("not_found", 404);
      if (found.revision !== body.expected_revision)
        return failure("stale_revision", 409, {
          current_revision: found.revision,
        });
      record = found;
      oldName = record.display_name;
      record.display_name = body.display_name;
      record.revision++;
    } else return failure("not_found", 404);
    if (kind !== "organizations") {
      const entity_kind = kind.slice(0, -1) as HistoryDto["entity_kind"];
      const action = method === "POST" ? "registered" : "renamed";
      history.push({
        schema_version: 1,
        event_id: id(),
        event_type: `registry.${entity_kind}_${action}`,
        organization_id: record.organization_id,
        product_id: record.product_id!,
        entity_id: identity(record)!,
        entity_kind,
        revision: record.revision,
        actor_id: "synthetic-owner",
        request_id: "synthetic-request",
        occurred_at: "2026-01-01T10:00:00Z",
        recorded_at: "2026-01-01T10:00:00Z",
        payload:
          action === "registered"
            ? { action, key: record.key, display_name: record.display_name }
            : {
                action,
                old_display_name: oldName,
                new_display_name: record.display_name,
              },
      });
    }
    return reply(record, method === "POST" ? 201 : 200);
  };
  return { fetcher, requests, history };
}

export function install() {
  const fixture = registryFixture();
  window.fetch = fixture.fetcher;
  return "Synthetic wire fixture installed for this browser page only";
}
