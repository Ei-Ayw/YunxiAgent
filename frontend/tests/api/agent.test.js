import { describe, it, expect } from "vitest";
import { parseSseEvent } from "../../src/api/agent.js";

describe("parseSseEvent", () => {
  it("parses langfuse event", () => {
    const out = parseSseEvent('data: {"langfuse":{"trace_id":"abc"}}\n\n');
    expect(out.langfuse.trace_id).toBe("abc");
  });

  it("parses tool_result event", () => {
    const out = parseSseEvent(
      'data: {"tool_result":{"tool_call_id":"c1","name":"sql","content":"ok","round":1}}\n\n'
    );
    expect(out.tool_result.name).toBe("sql");
    expect(out.tool_result.round).toBe(1);
  });

  it("returns done marker for [DONE]", () => {
    expect(parseSseEvent("data: [DONE]\n\n")).toEqual({ done: true });
  });

  it("returns null on garbage", () => {
    expect(parseSseEvent("not sse at all")).toBe(null);
    expect(parseSseEvent("data: {not json}\n\n")).toBe(null);
    expect(parseSseEvent(null)).toBe(null);
  });
});