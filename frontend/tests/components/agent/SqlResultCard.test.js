import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import SqlResultCard from "../../../src/components/agent/SqlResultCard.vue";

describe("SqlResultCard", () => {
  it("renders table with rows", () => {
    const w = mount(SqlResultCard, {
      props: {
        sql: "SELECT 1 AS a",
        columns: ["a"],
        rows: [[1]],
        exec_ms: 50,
        row_count: 1,
      },
    });
    expect(w.text()).toContain("SELECT 1");
    expect(w.text()).toContain("1");
  });

  it("renders empty state when no rows", () => {
    const w = mount(SqlResultCard, {
      props: { sql: "SELECT 1", columns: [], rows: [], exec_ms: 0, row_count: 0 },
    });
    expect(w.find("table").exists()).toBe(false);
  });
});