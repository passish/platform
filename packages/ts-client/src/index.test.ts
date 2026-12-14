import { describe, expect, it, vi } from "vitest";
import { getHealth } from "./index";

describe("health transport contract", () => {
  it("preserves deployment path and cancellation", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response('{"status":"ok"}'));
    const signal = new AbortController().signal;
    await expect(
      getHealth("https://example.invalid/api/", fetcher, signal),
    ).resolves.toEqual({ status: "ok" });
    expect(fetcher.mock.calls[0][0].toString()).toBe(
      "https://example.invalid/api/healthz",
    );
    expect(fetcher.mock.calls[0][1]?.signal).toBe(signal);
  });
  it.each([null, {}, { status: "failed" }])(
    "rejects malformed success: %j",
    async (body) => {
      const fetcher = vi
        .fn<typeof fetch>()
        .mockResolvedValue(Response.json(body));
      await expect(
        getHealth("https://example.invalid", fetcher),
      ).rejects.toThrow("Invalid health response");
    },
  );
  it("rejects HTTP errors", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response("", { status: 503 }));
    await expect(getHealth("https://example.invalid", fetcher)).rejects.toThrow(
      "503",
    );
  });
});
