export type Health = Readonly<{ status: "ok" }>;

export async function getHealth(
  baseUrl: string,
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<Health> {
  const response = await fetcher(
    new URL("healthz", `${baseUrl.replace(/\/$/, "")}/`),
    { signal },
  );
  if (!response.ok)
    throw new Error(`Health request failed: ${response.status}`);
  const data: unknown = await response.json();
  if (
    typeof data !== "object" ||
    data === null ||
    !("status" in data) ||
    data.status !== "ok"
  ) {
    throw new Error("Invalid health response");
  }
  return { status: "ok" };
}
