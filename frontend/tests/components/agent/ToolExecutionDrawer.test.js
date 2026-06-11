import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ToolExecutionDrawer from "../../../src/components/agent/ToolExecutionDrawer.vue";

describe("ToolExecutionDrawer", () => {
  it("renders no executions when empty", () => {
    const w = mount(ToolExecutionDrawer, { props: { events: [] } });
    expect(w.text()).toContain("暂无工具执行记录");
  });

  it("renders latency and status per event", () => {
    const w = mount(ToolExecutionDrawer, {
      props: {
        events: [{
          tool_name: "search_web", status: "ok", latency_ms: 230,
          args: { q: "x" }, output_excerpt: "result", error: null,
        }],
      },
    });
    expect(w.text()).toContain("search_web");
    expect(w.text()).toContain("230ms");
    expect(w.text()).toContain("ok");
  });
});