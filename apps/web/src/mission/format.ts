import type { MissionError, PlanDto, TaskView } from "./client";

/** Readable label for a closed wire value such as `awaiting_approval`. */
export const label = (value: string | null | undefined) =>
  value ? value.replaceAll("_", " ") : "unknown";

export const amounts = (value: Record<string, number> | undefined) => {
  const entries = Object.entries(value ?? {});
  return entries.length
    ? entries.map(([kind, amount]) => `${label(kind)} ${amount}`).join(", ")
    : "none";
};

/** Wire error with its stable reason, never the server's free-text detail. */
export const describe = (error: MissionError) =>
  error.reason
    ? `${error.message} Reason: ${label(error.reason)}.`
    : error.message;

/** Longest-path depth per task; the plan contract refuses cycles, so this terminates. */
export function layers(tasks: TaskView[]): Map<string, number> {
  const depth = new Map<string, number>();
  const byId = new Map(tasks.map((task) => [task.task_id, task]));
  const visit = (id: string, seen: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (seen.has(id)) return 0;
    seen.add(id);
    const after = byId.get(id)?.after ?? [];
    const value = after.length
      ? Math.max(...after.map((before) => visit(before, seen) + 1))
      : 0;
    depth.set(id, value);
    return value;
  };
  for (const task of tasks) visit(task.task_id, new Set());
  return depth;
}

/** Column by dependency depth, row by plan order within the column. */
export function place(tasks: TaskView[], dx: number, dy: number) {
  const depth = layers(tasks);
  const rows = new Map<number, number>();
  const result = new Map<string, { x: number; y: number }>();
  for (const task of tasks) {
    const column = depth.get(task.task_id) ?? 0;
    const row = rows.get(column) ?? 0;
    rows.set(column, row + 1);
    result.set(task.task_id, { x: 8 + column * dx, y: 8 + row * dy });
  }
  return result;
}

export function conditional(plan: PlanDto | undefined) {
  return (plan?.edges ?? []).filter((edge) => edge.kind === "conditional");
}

/** RFC 3339 UTC from a `datetime-local` value interpreted in the browser's zone. */
export function utc(local: string): string {
  const time = Date.parse(local);
  return Number.isFinite(time) ? new Date(time).toISOString() : "";
}
