export type Kind = "organizations" | "products" | "systems" | "environments";
export type Capability =
  "platform:organizations:create" | "registry:read" | "registry:write";
/** `products` access reads only `product_ids` (possibly none) and never writes. */
export type OrganizationGrant =
  | {
      organization_id: string;
      capabilities: Capability[];
      access: "organization";
      product_ids: null;
    }
  | {
      organization_id: string;
      capabilities: Capability[];
      access: "products";
      product_ids: string[];
    };
export interface Session {
  capabilities: Capability[];
  organizations: OrganizationGrant[];
}
export interface RecordDto {
  organization_id: string;
  product_id?: string;
  system_id?: string;
  environment_id?: string;
  key: string;
  display_name: string;
  revision: number;
}
export interface HistoryDto {
  schema_version: 1;
  event_id: string;
  event_type: string;
  organization_id: string;
  product_id: string;
  entity_id: string;
  entity_kind: "product" | "system" | "environment";
  revision: number;
  actor_id: string;
  request_id: string;
  occurred_at: string;
  recorded_at: string;
  payload:
    | { action: "registered"; key: string; display_name: string }
    | { action: "renamed"; old_display_name: string; new_display_name: string };
}
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
export interface Registration {
  key: string;
  display_name: string;
}
export interface Rename {
  display_name: string;
  expected_revision: number;
}
export interface FieldReason {
  path: string;
  reason: "required" | "invalid_format" | "out_of_range" | "unknown_field";
}
const messages = {
  unauthenticated: "Authentication is required. Reconnect your session.",
  forbidden:
    "You do not have permission for this operation. Refresh your session.",
  not_found: "This record is unavailable in the selected scope.",
  duplicate_key: "This key is already registered in this scope.",
  stale_revision:
    "This record has changed. Reload its revision, then explicitly retry your edit.",
  invalid_input:
    "The request is invalid. Check the form fields or refresh the registry.",
  unavailable:
    "The registry is unavailable. Read the current state before retrying a change.",
  invalid_response:
    "The registry returned an invalid response. Refresh before continuing.",
} as const;
export type ErrorCode = keyof typeof messages;
export class RegistryError extends Error {
  constructor(
    public code: ErrorCode,
    public fields: FieldReason[] = [],
    public existingId?: string,
    public currentRevision?: number,
  ) {
    super(messages[code]);
  }
}

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const uuid = (value: unknown): value is string =>
  typeof value === "string" &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const text = (value: unknown): value is string =>
  typeof value === "string" && value.trim().length > 0;
const revision = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 1;
function invalid(): never {
  throw new RegistryError("invalid_response");
}
export const recordId = (kind: Kind, record: RecordDto): string => {
  const id =
    kind === "organizations"
      ? record.organization_id
      : kind === "products"
        ? record.product_id
        : kind === "systems"
          ? record.system_id
          : record.environment_id;
  return id ?? invalid();
};
function parseRecord(
  value: unknown,
  kind: Kind,
  organization = "",
  product = "",
): RecordDto {
  if (
    !object(value) ||
    !uuid(value.organization_id) ||
    !text(value.key) ||
    !text(value.display_name) ||
    !revision(value.revision)
  )
    return invalid();
  if (
    !/^[a-z][a-z0-9-]{0,62}$/.test(value.key) ||
    [...value.display_name.trim()].length > 120
  )
    return invalid();
  if (kind === "organizations") return value as unknown as RecordDto;
  if (organization && value.organization_id !== organization) return invalid();
  if (!uuid(value.product_id)) return invalid();
  if (product && value.product_id !== product) return invalid();
  if (kind === "systems" && !uuid(value.system_id)) return invalid();
  if (kind === "environments" && !uuid(value.environment_id)) return invalid();
  return value as unknown as RecordDto;
}
function parseSession(value: unknown): Session {
  if (
    !object(value) ||
    !Array.isArray(value.capabilities) ||
    value.capabilities.some((c) => c !== "platform:organizations:create") ||
    !Array.isArray(value.organizations)
  )
    return invalid();
  for (const grant of value.organizations) {
    if (
      !object(grant) ||
      !uuid(grant.organization_id) ||
      !Array.isArray(grant.capabilities) ||
      grant.capabilities.some(
        (c) => c !== "registry:read" && c !== "registry:write",
      ) ||
      !(
        (grant.access === "organization" && grant.product_ids === null) ||
        (grant.access === "products" &&
          Array.isArray(grant.product_ids) &&
          grant.product_ids.every(uuid) &&
          !grant.capabilities.includes("registry:write"))
      )
    )
      return invalid();
  }
  return value as unknown as Session;
}
function parseHistory(
  value: unknown,
  organization: string,
  product: string,
): HistoryDto {
  if (
    !object(value) ||
    value.schema_version !== 1 ||
    !uuid(value.event_id) ||
    value.organization_id !== organization ||
    value.product_id !== product ||
    !uuid(value.entity_id) ||
    !["product", "system", "environment"].includes(String(value.entity_kind)) ||
    !revision(value.revision) ||
    !text(value.actor_id) ||
    !text(value.request_id) ||
    !object(value.payload)
  )
    return invalid();
  const payload = value.payload;
  if (payload.action === "registered") {
    if (!text(payload.key) || !text(payload.display_name)) return invalid();
  } else if (payload.action === "renamed") {
    if (!text(payload.old_display_name) || !text(payload.new_display_name))
      return invalid();
  } else return invalid();
  if (
    value.event_type !== `registry.${value.entity_kind}_${payload.action}` ||
    (value.entity_kind === "product" && value.entity_id !== product)
  )
    return invalid();
  for (const time of [value.occurred_at, value.recorded_at]) {
    if (
      typeof time !== "string" ||
      !/^\d{4}-\d\d-\d\dT.*(?:Z|\+00:00)$/.test(time) ||
      !Number.isFinite(Date.parse(time))
    )
      return invalid();
  }
  return value as unknown as HistoryDto;
}
function parsePage<T>(value: unknown, parse: (item: unknown) => T): Page<T> {
  if (
    !object(value) ||
    !Array.isArray(value.items) ||
    (value.next_cursor !== null && !text(value.next_cursor))
  )
    return invalid();
  return {
    items: value.items.map(parse),
    next_cursor: value.next_cursor as string | null,
  };
}
function parseError(value: unknown, status: number): RegistryError {
  const statuses: Record<number, ErrorCode> = {
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    503: "unavailable",
  };
  if (!object(value) || !object(value.error))
    return new RegistryError(statuses[status] ?? "invalid_response");
  const { code, details } = value.error;
  const expected: Partial<Record<ErrorCode, number>> = {
    unauthenticated: 401,
    forbidden: 403,
    not_found: 404,
    duplicate_key: 409,
    stale_revision: 409,
    invalid_input: 422,
    unavailable: 503,
  };
  if (
    typeof code !== "string" ||
    !(code in expected) ||
    expected[code as ErrorCode] !== status
  )
    return new RegistryError("invalid_response");
  const safe = object(details) ? details : {};
  const fields: FieldReason[] = [];
  if (code === "invalid_input") {
    if (!Array.isArray(safe.fields))
      return new RegistryError("invalid_response");
    for (const field of safe.fields) {
      if (
        !object(field) ||
        typeof field.path !== "string" ||
        !field.path.startsWith("/") ||
        /~(?![01])/.test(field.path) ||
        ![
          "required",
          "invalid_format",
          "out_of_range",
          "unknown_field",
        ].includes(String(field.reason))
      )
        return new RegistryError("invalid_response");
      fields.push(field as unknown as FieldReason);
    }
  }
  if (code === "duplicate_key" && !uuid(safe.existing_id))
    return new RegistryError("invalid_response");
  if (code === "stale_revision" && !revision(safe.current_revision))
    return new RegistryError("invalid_response");
  return new RegistryError(
    code as ErrorCode,
    fields,
    safe.existing_id as string | undefined,
    safe.current_revision as number | undefined,
  );
}

export class RegistryClient {
  constructor(
    private fetcher: typeof fetch = (...args) => fetch(...args),
    private token = "",
  ) {}
  private async request(
    path: string,
    signal?: AbortSignal,
    method = "GET",
    body?: Registration | Rename,
  ): Promise<unknown> {
    let response: Response;
    try {
      response = await this.fetcher(`/api/v1${path}`, {
        method,
        signal,
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          ...(body ? { "Content-Type": "application/json" } : {}),
          ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new RegistryError("unavailable");
    }
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      if (!response.ok) throw parseError(null, response.status);
      return invalid();
    }
    if (!response.ok) throw parseError(value, response.status);
    if (response.status !== (method === "POST" ? 201 : 200)) return invalid();
    return value;
  }
  private path(
    kind: Kind | "history",
    organization = "",
    product = "",
  ): string {
    if (kind === "organizations") return "/organizations";
    if (!uuid(organization) || (kind !== "products" && !uuid(product)))
      throw new RegistryError("invalid_input");
    return `/organizations/${organization}/products${kind === "products" ? "" : `/${product}/${kind}`}`;
  }
  async session(signal?: AbortSignal): Promise<Session> {
    return parseSession(await this.request("/session", signal));
  }
  async list(
    kind: Kind,
    organization = "",
    product = "",
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Page<RecordDto>> {
    const query = new URLSearchParams({
      limit: "50",
      ...(cursor ? { cursor } : {}),
    });
    return parsePage(
      await this.request(
        `${this.path(kind, organization, product)}?${query}`,
        signal,
      ),
      (value) => parseRecord(value, kind, organization, product),
    );
  }
  async product(
    organization: string,
    product: string,
    signal?: AbortSignal,
  ): Promise<RecordDto> {
    if (!uuid(product)) throw new RegistryError("invalid_input");
    return parseRecord(
      await this.request(
        `${this.path("products", organization)}/${product}`,
        signal,
      ),
      "products",
      organization,
      product,
    );
  }
  async history(
    organization: string,
    product: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Page<HistoryDto>> {
    const query = new URLSearchParams({
      limit: "50",
      ...(cursor ? { cursor } : {}),
    });
    return parsePage(
      await this.request(
        `${this.path("history", organization, product)}?${query}`,
        signal,
      ),
      (value) => parseHistory(value, organization, product),
    );
  }
  async register(
    kind: Kind,
    organization: string,
    product: string,
    command: Registration,
    signal?: AbortSignal,
  ): Promise<RecordDto> {
    return parseRecord(
      await this.request(
        this.path(kind, organization, product),
        signal,
        "POST",
        command,
      ),
      kind,
      organization,
      product,
    );
  }
  async rename(
    kind: Exclude<Kind, "organizations">,
    organization: string,
    product: string,
    id: string,
    command: Rename,
    signal?: AbortSignal,
  ): Promise<RecordDto> {
    if (!uuid(id)) throw new RegistryError("invalid_input");
    return parseRecord(
      await this.request(
        `${this.path(kind, organization, kind === "products" ? "" : product)}/${id}`,
        signal,
        "PATCH",
        command,
      ),
      kind,
      organization,
      kind === "products" ? id : product,
    );
  }
}
