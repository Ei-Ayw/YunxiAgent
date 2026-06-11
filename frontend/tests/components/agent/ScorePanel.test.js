import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ScorePanel from "../../../src/components/agent/ScorePanel.vue";

describe("ScorePanel", () => {
  it("shows Langfuse link when trace_id present", () => {
    const w = mount(ScorePanel, { props: { trace_id: "abc", rating: null } });
    const a = w.find("a.langfuse-link");
    expect(a.exists()).toBe(true);
    expect(a.attributes("href")).toContain("abc");
  });

  it("disables thumbs when no trace_id", () => {
    const w = mount(ScorePanel, { props: { trace_id: "", rating: null } });
    const btns = w.findAll("button");
    btns.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
  });

  it("emits rate event on click", async () => {
    const w = mount(ScorePanel, { props: { trace_id: "abc", rating: null } });
    await w.findAll("button")[0].trigger("click");
    expect(w.emitted("rate")[0]).toEqual(["up"]);
  });
});