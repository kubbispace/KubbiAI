"use strict";
const el = (id) => document.getElementById(id);
let current = null,
  stream = null,
  transcript = [],
  partial = "",
  busy = false;
const titles = {
  idle: "Pronto para investigar",
  running: "Investigação em andamento",
  error: "A execução não foi concluída. Confira a sessão e tente novamente.",
};
async function api(path, method = "GET", body) {
  const r = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401) {
    location.assign("/kubbi/login");
    throw Error("Autenticação necessária");
  }
  if (!r.ok)
    throw Error(
      r.status === 429
        ? "Capacidade ocupada. Tente novamente em instantes."
        : `Operação indisponível (${r.status})`,
    );
  return r.json();
}
function state(status) {
  busy = status === "running";
  el("send").disabled = busy;
  el("status").textContent = titles[status] || status;
}
function render() {
  el("messages").replaceChildren();
  for (const m of [
    ...transcript,
    ...(partial ? [{ role: "assistant", text: partial }] : []),
  ]) {
    if (!m.text) continue;
    if (m.role === "note") {
      // Bookkeeping of the agent (a summarized history), never the analyst's own words.
      const note = document.createElement("p");
      note.className = "note";
      note.textContent = m.text;
      el("messages").append(note);
      continue;
    }
    const box = document.createElement("div"),
      label = document.createElement("b"),
      user = m.role === "user",
      content = user ? document.createElement("span") : renderMarkdown(m.text);
    box.className = user ? "user" : "assistant";
    label.textContent = user ? "Você" : "KubbiAI";
    if (user) content.textContent = m.text;
    box.append(label, content);
    el("messages").append(box);
  }
  el("messages").scrollTop = el("messages").scrollHeight;
}
async function list() {
  const result = await api("/api/session");
  el("sessions").replaceChildren();
  for (const s of result.data) {
    const b = document.createElement("button");
    b.textContent = s.title;
    b.onclick = () => select(s.id).catch(showError);
    el("sessions").append(b);
  }
  return result.data;
}
function showError(e) {
  el("status").textContent = e.message;
  el("send").disabled = false;
}
async function select(id) {
  if (stream) stream.close();
  current = id;
  partial = "";
  const r = await api("/api/session/" + id + "/context");
  transcript = r.data.messages;
  state(r.data.status);
  render();
  history.replaceState(null, "", "#" + id);
  stream = new EventSource("/api/event?session=" + encodeURIComponent(id));
  stream.addEventListener("update", async (event) => {
    const e = JSON.parse(event.data);
    if (e.type === "snapshot") {
      transcript = e.messages;
      partial = e.partial || "";
      state(e.status);
      render();
    }
    if (e.type === "text_delta") {
      partial += e.text;
      render();
    }
    if (e.type === "text_replace") {
      partial = e.text;
      render();
    }
    if (e.type === "tool_start")
      el("status").textContent =
        e.name === "python" || e.name === "bash"
          ? "Executando " + (e.name === "bash" ? "bash" : "Python") + " no sandbox…"
          : "Querying " + (e.tool || e.name) + " via cluster worker…";
    if (e.type === "tool_end") {
      el("status").textContent = "Evidência recebida. Preparando resposta…";
      boards(true).catch(() => {});
      approvals().catch(() => {});
    }
    if (e.type === "status") {
      state(e.status);
      if (e.status !== "running") {
        approvals().catch(() => {});
        try {
          const final = await api("/api/session/" + id + "/context");
          transcript = final.data.messages;
          partial = "";
          render();
          await list();
        } catch (err) {
          showError(err);
        }
      }
    }
  });
  stream.onerror = () => {
    el("status").textContent = "Reconectando ao acompanhamento…";
  };
}
// Changes to the edge (workers.write) wait here for the analyst's own decision; the model
// cannot reach these routes, so only this page or the CLI releases a job.
function approvalCard(job) {
  const call = job.request.parameters || {};
  const box = document.createElement("div"),
    title = document.createElement("b"),
    detail = document.createElement("pre"),
    yes = document.createElement("button"),
    no = document.createElement("button");
  title.textContent = `Alteração aguardando aprovação: ${call.module}.${call.function} (job ${job.id})`;
  detail.textContent = JSON.stringify(call.parameters ?? {}, null, 2);
  yes.textContent = "Aprovar";
  no.textContent = "Recusar";
  no.className = "reject";
  const decide = async (decision) => {
    yes.disabled = no.disabled = true;
    try {
      await api("/kubbi/approvals/" + job.id, "POST", { decision });
      await approvals();
      if (current && !busy)
        await api("/api/session/" + current + "/prompt", "POST", {
          text:
            (decision === "approve" ? "Aprovei" : "Recusei") +
            " o job " +
            job.id +
            ". Acompanhe com a ferramenta job.",
          id: crypto.randomUUID(),
        });
    } catch (error) {
      showError(error);
      yes.disabled = no.disabled = false;
    }
  };
  yes.onclick = () => decide("approve");
  no.onclick = () => decide("reject");
  box.append(title, detail, yes, no);
  return box;
}
async function approvals() {
  const r = await api("/kubbi/approvals");
  el("approvals").replaceChildren(...r.data.map(approvalCard));
  el("approvals").hidden = !r.data.length;
}
setInterval(() => {
  if (!document.hidden) approvals().catch(() => {});
}, 15000);
// Dashboards the agent publishes from the sandbox open beside the chat, in an isolated frame.
let newestBoard = null;
function showBoard(id) {
  el("boards").value = id;
  el("board-frame").src = "/kubbi/dashboards/" + encodeURIComponent(id);
  el("board").hidden = false;
  document.querySelector("main").classList.add("with-board");
}
async function boards(openNew) {
  const r = await api("/kubbi/dashboards");
  el("boards").replaceChildren(
    ...r.data.map((b) => {
      const option = document.createElement("option");
      option.value = b.id;
      option.textContent = b.title;
      return option;
    }),
  );
  el("open-board").hidden = !r.data.length;
  const newest = r.data[0]?.id ?? null;
  if (openNew && newest && newest !== newestBoard) showBoard(newest);
  newestBoard = newest;
}
el("boards").onchange = () => showBoard(el("boards").value);
el("open-board").onclick = () =>
  el("boards").value && showBoard(el("boards").value);
el("close-board").onclick = () => {
  el("board").hidden = true;
  el("board-frame").src = "about:blank";
  document.querySelector("main").classList.remove("with-board");
};
async function create() {
  const r = await api("/api/session", "POST", {});
  await list();
  await select(r.data.id);
}
el("new").onclick = () => create().catch(showError);
el("cancel").onclick = () =>
  current &&
  api("/api/session/" + current + "/interrupt", "POST", {}).catch(showError);
el("compose").onsubmit = async (event) => {
  event.preventDefault();
  try {
    if (!current) await create();
    const text = el("prompt").value.trim();
    if (!text) return;
    state("running");
    partial = "";
    transcript.push({ role: "user", text });
    render();
    await api("/api/session/" + current + "/prompt", "POST", {
      text,
      id: crypto.randomUUID(),
    });
    el("prompt").value = "";
  } catch (error) {
    showError(error);
  }
};
list()
  .then(async (sessions) => {
    const id = location.hash.slice(1);
    if (sessions.some((s) => s.id === id)) await select(id);
    else if (sessions.length) await select(sessions[0].id);
    else state("idle");
    await boards(false);
    await approvals();
  })
  .catch(showError);
