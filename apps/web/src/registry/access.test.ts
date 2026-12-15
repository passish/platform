import { expect, it } from "vitest";
import { accessLoss, describeLoss } from "./access";
import type { OrganizationGrant, Session } from "./client";

const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const P1 = "00000000-0000-4000-8000-000000000101";
const P2 = "00000000-0000-4000-8000-000000000102";
const owner = (organization_id: string): OrganizationGrant => ({
  organization_id,
  capabilities: ["registry:read", "registry:write"],
  access: "organization",
  product_ids: null,
});
const reader = (
  organization_id: string,
  product_ids: string[],
): OrganizationGrant => ({
  organization_id,
  capabilities: ["registry:read"],
  access: "products",
  product_ids,
});
const session = (
  organizations: OrganizationGrant[],
  create = false,
): Session => ({
  capabilities: create ? ["platform:organizations:create"] : [],
  organizations,
});

it("reports nothing for unchanged, reordered or widened grants", () => {
  const before = session([reader(A, [P1, P2]), owner(B)], true);
  for (const after of [
    before,
    session([owner(B), reader(A, [P2, P1])], true),
    session([owner(A), owner(B), reader(P2, [])], true),
  ]) {
    expect(describeLoss(accessLoss(before, after))).toBe("");
  }
});

it("counts lost memberships, product access and write access per organization", () => {
  const before = session([owner(A), reader(B, [P1, P2])], true);
  expect(accessLoss(before, session([]))).toEqual({
    memberships: 2,
    products: 0,
    write: 0,
    organizationCreation: true,
  });
  // Demoted owner: organization-wide access narrowed and write removed.
  expect(
    accessLoss(before, session([reader(A, [P1]), reader(B, [P2, P1])], true)),
  ).toEqual({
    memberships: 0,
    products: 1,
    write: 1,
    organizationCreation: false,
  });
  // One product grant revoked, the other kept.
  expect(
    accessLoss(before, session([owner(A), reader(B, [P2])], true)).products,
  ).toBe(1);
});

it("treats a removed read capability as lost product access", () => {
  const before = session([owner(A)]);
  const after = session([{ ...owner(A), capabilities: ["registry:write"] }]);
  expect(accessLoss(before, after).products).toBe(1);
});

it("describes a loss without names or IDs", () => {
  const text = describeLoss(
    accessLoss(session([owner(A), owner(B)], true), session([reader(A, [P1])])),
  );
  expect(text).toBe(
    "Your access changed. Removed: membership of 1 organization; product access in 1 organization; write access in 1 organization; permission to create organizations. The session was refreshed; select a product again.",
  );
  for (const id of [A, B, P1]) expect(text).not.toContain(id);
});
