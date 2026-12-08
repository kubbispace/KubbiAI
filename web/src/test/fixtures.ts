// Small work fixtures for behaviour tests (team 3 "SecOps").
export const SCHEMA = {
  types: [
    { key: "story", name: "Story", level: 0, pipeline: true, icon: "book", color: "#2563eb" },
    { key: "task", name: "Task", level: 0, pipeline: false, icon: "check", color: "#4b5563" },
  ],
  workflow: {
    name: "Default",
    statuses: [
      { key: "todo", name: "To Do", category: "todo" },
      { key: "doing", name: "In Progress", category: "in_progress" },
      { key: "done", name: "Done", category: "done" },
    ],
    transitions: [
      { from: "*", to: "todo" },
      { from: "*", to: "doing" },
      { from: "*", to: "done" },
    ],
  },
  fields: [],
  link_types: [],
  priorities: [
    { value: 1, name: "Highest" },
    { value: 3, name: "Medium" },
  ],
};

export const item = (key: string, title: string, status = "todo", extra: Record<string, unknown> = {}) => ({
  key,
  title,
  type: "story",
  status,
  status_category: status === "done" ? "done" : status === "doing" ? "in_progress" : "todo",
  team_id: 3,
  priority: 3,
  rank: key,
  labels: [],
  components: [],
  fields: {},
  version: 1,
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T10:00:00Z",
  ...extra,
});
