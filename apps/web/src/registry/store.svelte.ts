/* eslint-disable svelte/prefer-svelte-reactivity -- Sets are request-local deduplication scratch data, never reactive view state. */
import { accessLoss, describeLoss } from "./access";
import { RegistryClient, RegistryError, recordId } from "./client";
import type {
  HistoryDto,
  Kind,
  Page,
  RecordDto,
  Registration,
  Rename,
  Session,
} from "./client";

type Status = "idle" | "loading" | "ready" | "error";
export type SaveResult =
  | { status: "saved"; record: RecordDto }
  | { status: "error"; error: RegistryError }
  | { status: "discarded" };
const empty = <T>(): Page<T> => ({ items: [], next_cursor: null });
const safeError = (error: unknown) =>
  error instanceof RegistryError ? error : new RegistryError("unavailable");
type Ticket = {
  generation: number;
  organization: string;
  product: string;
  signal: AbortSignal;
};

export class RegistryStore {
  session = $state<Session | null>(null);
  organizations = $state<Page<RecordDto>>(empty());
  products = $state<Page<RecordDto>>(empty());
  systems = $state<Page<RecordDto>>(empty());
  environments = $state<Page<RecordDto>>(empty());
  history = $state<Page<HistoryDto>>(empty());
  organizationId = $state("");
  productId = $state("");
  sessionStatus = $state<Status>("idle");
  productsStatus = $state<Status>("idle");
  detailsStatus = $state<Status>("idle");
  error = $state<RegistryError | null>(null);
  notice = $state("");
  mutationPending = $state(false);
  morePending = $state(false);
  scopeEpoch = $state(0);
  private generation = 0;
  /** Grants of the last session shown while a refresh is pending; never rendered. */
  private baseline: Session | null = null;
  private abort = new AbortController();

  constructor(private client: RegistryClient) {}
  get organization() {
    return this.organizations.items.find(
      (item) => item.organization_id === this.organizationId,
    );
  }
  get product() {
    return this.products.items.find(
      (item) => item.product_id === this.productId,
    );
  }
  get canWrite() {
    return (
      this.session?.organizations.some(
        (grant) =>
          grant.organization_id === this.organizationId &&
          grant.capabilities.includes("registry:write"),
      ) ?? false
    );
  }
  get canRead() {
    return (
      this.session?.organizations.some(
        (grant) =>
          grant.organization_id === this.organizationId &&
          grant.capabilities.includes("registry:read"),
      ) ?? false
    );
  }
  /** Whether the session grant covers a product of the selected organization. */
  private covers(product: string) {
    const grant = this.session?.organizations.find(
      (item) => item.organization_id === this.organizationId,
    );
    return (
      grant !== undefined &&
      (grant.access === "organization" || grant.product_ids.includes(product))
    );
  }
  /** A product outside the grant is a contract violation, never shown. */
  private checkProducts(page: Page<RecordDto>) {
    if (page.items.some((item) => !this.covers(item.product_id ?? "")))
      throw new RegistryError("invalid_response");
    return page;
  }
  /**
   * Access to the selected scope was lost elsewhere, for example a revoked grant
   * seen by the mission workspace. Erase everything and read a fresh session.
   */
  async scopeLost() {
    await this.connect();
    if (this.sessionStatus === "ready")
      this.notice =
        "Your access changed. The session was refreshed; select a product again.";
  }
  /**
   * The user asked for a fresh session (#78). Scoped data is erased as by
   * `connect`. Access the new session no longer grants is announced without
   * naming it; unchanged or reordered grants are reported as unchanged. Nothing
   * is announced if a later action superseded the read or it failed. The
   * comparison is with the last session shown, so a refresh repeated while one
   * is pending, or after a failed one, still reports the loss. A session still
   * being read (status loading) was never shown and is not a baseline. Without
   * a baseline, a success is reported neutrally.
   */
  async refreshSession() {
    if (this.session && this.sessionStatus === "ready")
      this.baseline = this.session;
    const refresh = this.connect(),
      ticket = this.ticket();
    await refresh;
    if (!this.current(ticket) || this.sessionStatus !== "ready") return;
    const before = this.baseline;
    this.baseline = null;
    this.notice = !before
      ? "Session refreshed."
      : describeLoss(accessLoss(before, this.session!)) ||
        "Session refreshed. No access was removed.";
  }
  private ticket(): Ticket {
    return {
      generation: this.generation,
      organization: this.organizationId,
      product: this.productId,
      signal: this.abort.signal,
    };
  }
  private current(ticket: Ticket) {
    return (
      !ticket.signal.aborted &&
      ticket.generation === this.generation &&
      ticket.organization === this.organizationId &&
      ticket.product === this.productId
    );
  }
  private begin(selection = true) {
    this.abort.abort();
    this.abort = new AbortController();
    this.generation++;
    if (selection) this.scopeEpoch++;
    this.mutationPending = false;
    this.morePending = false;
    this.error = null;
    this.notice = "";
  }
  private clearDetails() {
    this.systems = empty();
    this.environments = empty();
    this.history = empty();
    this.detailsStatus = "idle";
  }
  dispose() {
    this.begin();
    this.baseline = null;
    this.session = null;
    this.organizationId = "";
    this.productId = "";
    this.organizations = empty();
    this.products = empty();
    this.clearDetails();
  }
  async connect() {
    this.begin();
    this.session = null;
    this.organizationId = "";
    this.productId = "";
    this.organizations = empty();
    this.products = empty();
    this.clearDetails();
    this.productsStatus = "idle";
    this.sessionStatus = "loading";
    const ticket = this.ticket();
    try {
      const session = await this.client.session(ticket.signal);
      if (!this.current(ticket)) return;
      this.session = session;
      const organizations = await this.client.list(
        "organizations",
        "",
        "",
        undefined,
        ticket.signal,
      );
      if (!this.current(ticket)) return;
      if (
        organizations.items.some(
          (item) =>
            !session.organizations.some(
              (grant) => grant.organization_id === item.organization_id,
            ),
        )
      )
        throw new RegistryError("invalid_response");
      this.organizations = organizations;
      this.sessionStatus = "ready";
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        this.session = null;
        this.sessionStatus = "error";
      }
    }
  }
  async selectOrganization(id: string) {
    this.begin();
    this.organizationId = id;
    this.productId = "";
    this.products = empty();
    this.clearDetails();
    if (!id) {
      this.productsStatus = "idle";
      return;
    }
    if (!this.canRead) {
      this.error = new RegistryError("forbidden");
      this.productsStatus = "error";
      return;
    }
    const ticket = this.ticket();
    this.productsStatus = "loading";
    try {
      const page = await this.client.list(
        "products",
        id,
        "",
        undefined,
        ticket.signal,
      );
      if (this.current(ticket)) {
        this.products = this.checkProducts(page);
        this.productsStatus = "ready";
      }
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        this.productsStatus = "error";
        await this.refreshDenied(this.error);
      }
    }
  }
  async selectProduct(id: string) {
    this.begin();
    this.productId = id;
    this.clearDetails();
    if (id && !this.product) {
      this.productId = "";
      this.error = new RegistryError("not_found");
      return;
    }
    if (id) await this.loadDetails(this.ticket());
  }
  private async loadDetails(ticket: Ticket) {
    this.detailsStatus = "loading";
    try {
      const [systems, environments, history] = await Promise.all([
        this.client.list(
          "systems",
          ticket.organization,
          ticket.product,
          undefined,
          ticket.signal,
        ),
        this.client.list(
          "environments",
          ticket.organization,
          ticket.product,
          undefined,
          ticket.signal,
        ),
        this.client.history(
          ticket.organization,
          ticket.product,
          undefined,
          ticket.signal,
        ),
      ]);
      if (!this.current(ticket)) return;
      this.systems = systems;
      this.environments = environments;
      this.history = history;
      this.detailsStatus = "ready";
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        this.detailsStatus = "error";
        await this.refreshDenied(this.error);
      }
    }
  }
  async reload() {
    const organization = this.organizationId,
      product = this.productId;
    if (!organization) return this.connect();
    this.begin(false);
    this.clearDetails();
    if (product) this.detailsStatus = "loading";
    this.products = empty();
    this.productsStatus = "loading";
    const ticket = this.ticket();
    try {
      const page = await this.client.list(
        "products",
        organization,
        "",
        undefined,
        ticket.signal,
      );
      // The selected record may be beyond the first page. Fetch it explicitly.
      const selected = product
        ? await this.client.product(organization, product, ticket.signal)
        : undefined;
      if (!this.current(ticket)) return;
      this.checkProducts(page);
      if (selected && !this.covers(selected.product_id ?? ""))
        throw new RegistryError("invalid_response");
      this.products = selected
        ? {
            ...page,
            items: [
              ...page.items.filter((item) => item.product_id !== product),
              selected,
            ],
          }
        : page;
      this.productsStatus = "ready";
      if (product) await this.loadDetails(ticket);
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        this.productsStatus = "error";
        this.clearDetails();
        if (product) this.detailsStatus = "error";
        await this.refreshDenied(this.error);
      }
    }
  }
  async more(kind: Kind | "history") {
    if (this.morePending) return;
    const page = this[kind];
    if (!page.next_cursor) return;
    const ticket = this.ticket();
    this.morePending = true;
    try {
      const next =
        kind === "history"
          ? await this.client.history(
              ticket.organization,
              ticket.product,
              page.next_cursor,
              ticket.signal,
            )
          : await this.client.list(
              kind,
              ticket.organization,
              kind === "products" || kind === "organizations"
                ? ""
                : ticket.product,
              page.next_cursor,
              ticket.signal,
            );
      if (!this.current(ticket)) return;
      if (next.next_cursor === page.next_cursor)
        throw new RegistryError("invalid_response");
      if (kind === "history") {
        const ids = new Set(this.history.items.map((item) => item.event_id));
        this.history = {
          items: [
            ...this.history.items,
            ...(next.items as HistoryDto[]).filter(
              (item) => !ids.has(item.event_id),
            ),
          ],
          next_cursor: next.next_cursor,
        };
      } else {
        const items = next.items as RecordDto[];
        if (kind === "products") this.checkProducts(next as Page<RecordDto>);
        if (
          kind === "organizations" &&
          items.some(
            (item) =>
              !this.session?.organizations.some(
                (grant) => grant.organization_id === item.organization_id,
              ),
          )
        )
          throw new RegistryError("invalid_response");
        const ids = new Set(
          this[kind].items.map((item) => recordId(kind, item)),
        );
        this[kind] = {
          items: [
            ...this[kind].items,
            ...items.filter((item) => !ids.has(recordId(kind, item))),
          ],
          next_cursor: next.next_cursor,
        };
      }
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        await this.refreshDenied(this.error);
      }
    } finally {
      if (this.current(ticket)) this.morePending = false;
    }
  }
  async refreshRecord(
    kind: Exclude<Kind, "organizations">,
    id: string,
  ): Promise<boolean> {
    const ticket = this.ticket();
    try {
      let found: RecordDto | undefined;
      if (kind === "products")
        found = await this.client.product(
          ticket.organization,
          id,
          ticket.signal,
        );
      else {
        let cursor: string | undefined;
        const seen = new Set<string>();
        // Explicit conflict reconciliation is bounded; input survives an inconclusive scan.
        for (let pageNumber = 0; pageNumber < 20; pageNumber++) {
          const page = await this.client.list(
            kind,
            ticket.organization,
            ticket.product,
            cursor,
            ticket.signal,
          );
          if (!this.current(ticket)) return false;
          found = page.items.find((item) => recordId(kind, item) === id);
          if (found || !page.next_cursor) break;
          if (seen.has(page.next_cursor))
            throw new RegistryError("invalid_response");
          seen.add(page.next_cursor);
          cursor = page.next_cursor;
        }
      }
      if (!this.current(ticket)) return false;
      if (!found) {
        this.error = new RegistryError("not_found");
        return false;
      }
      this[kind] = {
        ...this[kind],
        items: this[kind].items.map((item) =>
          recordId(kind, item) === id ? found! : item,
        ),
      };
      return true;
    } catch (error) {
      if (this.current(ticket)) {
        this.error = safeError(error);
        await this.refreshDenied(this.error);
      }
      return false;
    }
  }
  /**
   * A denial, or a not-found inside a selected organization (a revoked product
   * grant or membership), erases scoped state and reads a fresh session.
   */
  private async refreshDenied(error: RegistryError) {
    if (
      error.code === "unauthenticated" ||
      error.code === "forbidden" ||
      (error.code === "not_found" && this.organizationId !== "")
    ) {
      const refresh = this.connect(),
        ticket = this.ticket();
      await refresh;
      if (this.current(ticket)) this.error ??= error;
    }
  }
  async save(
    kind: Kind,
    command: Registration | Rename,
    record?: RecordDto,
  ): Promise<SaveResult> {
    if (this.mutationPending) return { status: "discarded" };
    const allowed =
      kind === "organizations"
        ? this.session?.capabilities.includes("platform:organizations:create")
        : this.canWrite;
    if (!allowed)
      return { status: "error", error: new RegistryError("forbidden") };
    const ticket = this.ticket();
    this.mutationPending = true;
    this.notice = "";
    try {
      const result =
        record && kind !== "organizations"
          ? await this.client.rename(
              kind,
              ticket.organization,
              ticket.product,
              recordId(kind, record),
              command as Rename,
              ticket.signal,
            )
          : await this.client.register(
              kind,
              kind === "organizations" ? "" : ticket.organization,
              kind === "products" ? "" : ticket.product,
              command as Registration,
              ticket.signal,
            );
      if (!this.current(ticket)) return { status: "discarded" };
      if (kind === "organizations") {
        const refresh = this.connect(),
          refreshed = this.ticket();
        await refresh;
        if (!this.current(refreshed)) return { status: "discarded" };
        // connect() invalidates the mutation ticket; use the fresh verified grants.
        if (
          this.session?.organizations.some(
            (grant) => grant.organization_id === result.organization_id,
          )
        ) {
          if (
            !this.organizations.items.some(
              (item) => item.organization_id === result.organization_id,
            )
          )
            this.organizations.items = [...this.organizations.items, result];
        }
      } else if (kind === "products") {
        this.products = {
          ...this.products,
          items: [
            ...this.products.items.filter(
              (item) => item.product_id !== result.product_id,
            ),
            result,
          ],
        };
        void this.selectProduct(result.product_id!);
      } else {
        void this.reload();
      }
      this.notice =
        "Saved. Read the updated registry state before making another change.";
      return { status: "saved", record: result };
    } catch (error) {
      if (!this.current(ticket)) return { status: "discarded" };
      const failure = safeError(error);
      if (failure.code === "unauthenticated" || failure.code === "forbidden") {
        await this.refreshDenied(failure);
        return { status: "discarded" };
      }
      return { status: "error", error: failure };
    } finally {
      if (this.current(ticket)) this.mutationPending = false;
    }
  }
  async reveal(
    kind: Exclude<Kind, "organizations">,
    id: string,
  ): Promise<boolean> {
    const ticket = this.ticket();
    if (kind === "products") {
      try {
        const item = await this.client.product(
          ticket.organization,
          id,
          ticket.signal,
        );
        if (!this.current(ticket)) return false;
        this.products.items = [
          ...this.products.items.filter((record) => record.product_id !== id),
          item,
        ];
        const selection = this.selectProduct(id),
          selected = this.ticket();
        await selection;
        return this.current(selected);
      } catch (error) {
        if (this.current(ticket)) this.error = safeError(error);
        return false;
      }
    }
    // Load at most one more page per explicit action; no unbounded background scan.
    if (!this[kind].items.some((item) => recordId(kind, item) === id))
      await this.more(kind);
    if (!this.current(ticket)) return false;
    return this[kind].items.some((item) => recordId(kind, item) === id);
  }
}
