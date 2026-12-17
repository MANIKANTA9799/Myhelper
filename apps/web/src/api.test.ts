import { afterEach, describe, expect, it, vi } from "vitest";
import { Api, ApiError, projectName, sourceLabel } from "./api";

afterEach(() => vi.unstubAllGlobals());

describe("display helpers", () => {
  it("handles Windows and Unix project paths", () => {
    expect(projectName("C:\\Projects\\Example\\")).toBe("Example");
    expect(projectName("/home/user/example/")).toBe("example");
  });

  it("formats single lines and ranges", () => {
    expect(sourceLabel({ path: "src/main.py", start_line: 4, end_line: 4 })).toBe("src/main.py:4");
    expect(sourceLabel({ path: "src/main.py", start_line: 4, end_line: 9 })).toBe("src/main.py:4–9");
  });
});

describe("API client", () => {
  it("sends the bearer token and JSON to the local API", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 1 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(new Api("token").request("/projects", "POST", { root: "/project" })).resolves.toEqual({ id: 1 });
    expect(fetchMock).toHaveBeenCalledWith("/api/projects", {
      method: "POST",
      headers: { Authorization: "Bearer token", "Content-Type": "application/json" },
      body: JSON.stringify({ root: "/project" }),
    });
  });

  it("reports server errors and connection failures", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Index first" }), { status: 409 }))
      .mockRejectedValueOnce(new Error("offline"));
    vi.stubGlobal("fetch", fetchMock);
    const api = new Api("token");
    await expect(api.request("/projects")).rejects.toMatchObject({ status: 409, message: "Index first" });
    await expect(api.request("/projects")).rejects.toBeInstanceOf(ApiError);
  });

  it("accepts an empty response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(new Api("token").request("/projects/1", "DELETE")).resolves.toBeUndefined();
  });
});
