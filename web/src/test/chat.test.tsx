import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp } from "./app";

// jsdom has no EventSource: the Chat page follows its conversation through one.
class QuietEventSource {
  static last: QuietEventSource | null = null;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    QuietEventSource.last = this;
  }
  addEventListener() {}
  close() {}
}

const where = () => screen.getByTestId("location").textContent;
const SESSION = { id: "chat_1", title: "New conversation", status: "idle", created_at: "2026-12-02T10:00:00Z", updated_at: "2026-12-02T10:00:00Z", platform_model: null };
const APPROVAL = {
  id: 7,
  kind: "panos",
  connector: "Palo Alto PAN-OS",
  action: "block_ip",
  label: "Block IP",
  description: null,
  params: { ip: "203.0.113.77" },
  by_agent: true,
  connection: "fw01",
  subject: "ana",
  created_at: "2026-12-02T10:00:00Z",
};

describe("Chat", () => {
  beforeEach(() => vi.stubGlobal("EventSource", QuietEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("starts a conversation with the first message and follows it", async () => {
    const user = userEvent.setup();
    const { calls } = mockApi({
      "GET /chat/sessions": { data: [] },
      "POST /chat/sessions": { data: SESSION },
      "GET /chat/sessions/chat_1/context": { data: { ...SESSION, messages: [], steps: [] } },
      "POST /chat/sessions/chat_1/prompt": { status: 202, body: { data: { accepted: true } } },
      "GET /integrations/tools/calls/pending": { data: [] },
      "GET /code/runners": { data: [], local_allowed: true },
    });
    renderApp("/chat");
    expect(await screen.findByText("Start a conversation")).toBeTruthy();
    await user.type(screen.getByLabelText("Message"), "Any suspicious login today?{Enter}");
    await waitFor(() => expect(where()).toBe("/chat/chat_1"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/chat/sessions/chat_1/prompt")).toBe(true));
    const prompt = calls.find((c) => c.path === "/chat/sessions/chat_1/prompt");
    const body = prompt?.body as { text: string; codigo_em?: string } | undefined;
    expect(body?.text).toBe("Any suspicious login today?");
    // Where the code runs goes with the message (auto unless the person picks another).
    expect(body?.codigo_em).toBe("auto");
    expect(QuietEventSource.last?.url).toBe("/kubbi/platform/api/chat/events?session=chat_1");
  });

  it("shows in the conversation only the changes it asked for", async () => {
    const user = userEvent.setup();
    const step = { id: "c1", name: "panos_block_ip_5", tool: "Block IP · fw01", status: "pending", anchor: 1, approval_id: 7, args: { ip: "203.0.113.77" } };
    const { calls } = mockApi({
      "GET /chat/sessions": { data: [SESSION] },
      "GET /chat/sessions/chat_1/context": { data: { ...SESSION, messages: [{ role: "user", text: "Block it" }], steps: [step] } },
      // An admin's list has everyone's; this person also has a change from outside this conversation (9).
      "GET /integrations/tools/calls/pending": {
        data: [APPROVAL, { ...APPROVAL, id: 9, label: "Block IP (tagged)" }, { ...APPROVAL, id: 8, subject: "other-person" }],
      },
      "GET /code/runners": { data: [], local_allowed: true },
      "POST /integrations/tools/calls/7/approve": { status: "done" },
      "POST /chat/sessions/chat_1/prompt": { status: 202, body: { data: { accepted: true } } },
    });
    renderApp("/chat/chat_1");
    const thread = await screen.findByRole("region", { name: "Conversation" });
    await waitFor(() => expect(within(thread).getAllByRole("region", { name: "Approval: Block IP" })).toHaveLength(1));
    expect(within(thread).queryByRole("region", { name: "Approval: Block IP (tagged)" })).toBeNull();
    // The side panel (opened by itself) lists all of the person's pending changes, never someone else's.
    const panel = screen.getByRole("complementary", { name: "Panel" });
    expect(within(panel).getAllByRole("region").map((r) => r.getAttribute("aria-label"))).toEqual(["Approval: Block IP", "Approval: Block IP (tagged)"]);
    await user.click(within(thread).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/integrations/tools/calls/7/approve")).toBe(true));
    expect(calls.some((c) => c.path === "/integrations/tools/calls/8/approve")).toBe(false);
  });
});
