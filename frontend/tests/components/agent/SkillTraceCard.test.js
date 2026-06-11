import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import SkillTraceCard from "../../../src/components/agent/SkillTraceCard.vue";

describe("SkillTraceCard", () => {
  it("renders hits", () => {
    const w = mount(SkillTraceCard, {
      props: { hits: [{ name: "pdf", score: 0.9 }] },
    });
    expect(w.text()).toContain("pdf");
    expect(w.text()).toContain("0.90");
  });

  it("renders empty state", () => {
    const w = mount(SkillTraceCard, { props: { hits: [] } });
    expect(w.text()).toContain("未命中");
  });
});