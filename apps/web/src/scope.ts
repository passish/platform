// Presentation input only; this is not a backend DTO or authorization boundary.
export type ScopeState =
  | { status: "loading" }
  | { status: "error" }
  | {
      status: "ready";
      organizations: readonly {
        id: string;
        name: string;
        products: readonly { id: string; name: string }[];
      }[];
    };
