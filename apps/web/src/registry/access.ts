import type { OrganizationGrant, Session } from "./client";

/**
 * Access that a fresh session no longer grants, compared with the session it
 * replaces (#78). Each count is a number of organizations. Grants are matched by
 * organization and product IDs are compared as sets, so a reordered session is
 * unchanged. Gained access is not reported.
 */
export interface AccessLoss {
  memberships: number;
  products: number;
  write: number;
  organizationCreation: boolean;
}

function reducedProducts(before: OrganizationGrant, after: OrganizationGrant) {
  if (
    before.capabilities.includes("registry:read") &&
    !after.capabilities.includes("registry:read")
  )
    return true;
  if (after.access === "organization") return false;
  if (before.access === "organization") return true;
  const kept = new Set(after.product_ids);
  return before.product_ids.some((id) => !kept.has(id));
}

export function accessLoss(before: Session, after: Session): AccessLoss {
  const loss: AccessLoss = {
    memberships: 0,
    products: 0,
    write: 0,
    organizationCreation:
      before.capabilities.includes("platform:organizations:create") &&
      !after.capabilities.includes("platform:organizations:create"),
  };
  for (const grant of before.organizations) {
    const now = after.organizations.find(
      (item) => item.organization_id === grant.organization_id,
    );
    if (!now) {
      loss.memberships++;
      continue;
    }
    if (reducedProducts(grant, now)) loss.products++;
    if (
      grant.capabilities.includes("registry:write") &&
      !now.capabilities.includes("registry:write")
    )
      loss.write++;
  }
  return loss;
}

const organizations = (count: number) =>
  `${count} organization${count === 1 ? "" : "s"}`;

/**
 * A notice without names or IDs: what was revoked is not kept or repeated.
 * Empty when nothing was lost.
 */
export function describeLoss(loss: AccessLoss) {
  const parts = [
    loss.memberships && `membership of ${organizations(loss.memberships)}`,
    loss.products && `product access in ${organizations(loss.products)}`,
    loss.write && `write access in ${organizations(loss.write)}`,
    loss.organizationCreation && "permission to create organizations",
  ].filter(Boolean);
  if (parts.length === 0) return "";
  return `Your access changed. Removed: ${parts.join("; ")}. The session was refreshed; select a product again.`;
}
