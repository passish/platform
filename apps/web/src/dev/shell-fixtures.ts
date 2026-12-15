import type { ScopeState } from "../scope";

// Imported only behind import.meta.env.DEV; never bundled into production.
export function shellFixture(name: string | null): ScopeState | undefined {
  switch (name) {
    case "ready":
      return {
        status: "ready",
        organizations: [
          {
            id: "sample-studio",
            name: "Sample Studio",
            products: [
              { id: "sample-shop", name: "Sample Shop" },
              { id: "sample-booking", name: "Sample Booking" },
            ],
          },
          { id: "empty-studio", name: "Empty Studio", products: [] },
        ],
      };
    case "loading":
      return { status: "loading" };
    case "error":
      return { status: "error" };
    case "empty":
      return { status: "ready", organizations: [] };
    default:
      return undefined;
  }
}
