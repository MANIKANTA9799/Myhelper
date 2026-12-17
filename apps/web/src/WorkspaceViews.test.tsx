import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Api } from "./api";
import { Architecture, Dashboard, MemoryView, Privacy, Workflows } from "./WorkspaceViews";

const api = new Api("test-token");
const project = { id: 1, root: "/projects/demo", indexed_at_ns: "123", file_count: 3 };

describe("workspace views", () => {
  it("offers project registration when the dashboard has no project", () => {
    const html = renderToStaticMarkup(<Dashboard api={api} project={null} navigate={() => {}}
      addProject={() => {}} refresh={() => {}} />);
    expect(html).toContain("Project dashboard");
    expect(html).toContain("Add your first project");
  });

  it("renders project and review surfaces before polling completes", () => {
    expect(renderToStaticMarkup(<Dashboard api={api} project={project} navigate={() => {}}
      addProject={() => {}} refresh={() => {}} />)).toContain("/projects/demo");
    expect(renderToStaticMarkup(<Architecture api={api} project={project} />)).toContain("Directory structure");
    expect(renderToStaticMarkup(<MemoryView api={api} project={project} />)).toContain("Memory review");
    expect(renderToStaticMarkup(<MemoryView api={api} project={project} />)).toContain("Create proposal");
    expect(renderToStaticMarkup(<Workflows api={api} project={project} />)).toContain("Start an engineering run");
  });

  it("explains local data and cloud consent without a provider configured", () => {
    const html = renderToStaticMarkup(<Privacy api={api} config={null} onSave={() => {}} openSettings={() => {}} />);
    expect(html).toContain("without application encryption");
    expect(html).toContain("consent for each prepared request");
  });
});
