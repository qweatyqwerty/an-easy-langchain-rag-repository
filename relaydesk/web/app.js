import { request, watchJob, workspace, customerFor } from "./transport.js";
import { $, button, closeDialog, dialogForm, el, field, formatDate, metric, notify, pill, showDialog, stages } from "./ui.js";
import { inspectorView, turnElement } from "./conversation.js";
import { mountIncidents } from "./incidents.js";
import { mountKnowledgeGraph } from "./knowledge-graph.js";
import { graphResults, mountWiki } from "./wiki.js";
import { openReport } from "./reports.js";
import { readRoute, routeHash, views } from "./navigation.js";
import {
  documentPage, documentPicker, documentTable, editMemory, jobDialog, jobMetrics, jobStats, jobTable, memoryList,
  reviewMemory, searchHits, settingsDialog, textInput
} from "./manage.js";

const state = {
  catalog: [], settings: { chat: false, vectors: false }, current: null, view: "assistant", key: null, panel: null,
  docs: [], summary: {}, memorySettings: {}, thread: null, archived: false, execution: null, submitting: null,
  inspector: "evidence", inspecting: null, selection: new Set(), scoped: new Set(),
  threadItems: [], memoryItems: [], jobItems: [], memoryStatus: "active", idempotency: null
};
let workspaceToken = 0;
let viewToken = 0;
let threadToken = 0;
let listToken = 0;
let memoryToken = 0;
let jobsToken = 0;
let detachWatch = null;
let detachReport = null;
let threadSearchTimer;
let memorySearchTimer;

const scope = () => state.current?.id;
const endpoint = suffix => workspace(scope(), suffix);
const randomKey = () => crypto.randomUUID();
const openingThread = () => state.view === "assistant" && Boolean(state.key && state.thread?.id !== state.key);

function saved(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    return null;
  }
  return value;
}

function run(action) {
  return async (...args) => {
    try { return await action(...args); }
    catch (error) { notify(error.message || "操作未完成，请重试。", true); }
  };
}

const incidents = mountIncidents({
  scope,
  active: (key = null, panel = null) => state.view === "incidents" && state.key === key && state.panel === panel,
  readOnly: () => state.current?.read_only,
  navigate: (key, panel) => setView("incidents", { key, panel }),
  report: key => setView("reports", { key }),
  openThread: (thread, revision) => openThread(thread, true, revision),
  openDocument,
  run,
});

const wiki = mountWiki({
  scope, active: key => state.view === "wiki" && state.key === key,
  navigate: key => setView("wiki", { key }), openJobs: () => setView("jobs"),
  openGraph: key => setView("knowledge-graph", { key }), run
});

const knowledgeGraph = mountKnowledgeGraph({
  scope, active: key => state.view === "knowledge-graph" && state.key === key,
  navigate: key => setView("knowledge-graph", { key }), wiki: key => setView("wiki", { key }),
  documentPage: openDocument, run
});

function renderCatalog() {
  const select = $("workspace-select");
  select.replaceChildren(...state.catalog.map(item => {
    const option = el("option", item.name);
    option.value = item.id;
    return option;
  }));
  select.value = scope() || "";
}

function stopWatch() {
  detachWatch?.();
  detachWatch = null;
  state.execution = null;
}

function updateBadges() {
  for (const [name, value] of [["pending-count", state.summary.pending_memories], ["active-count", state.summary.active_jobs]]) {
    $(name).hidden = !value;
    $(name).textContent = value || "";
  }
  $("doc-stats").replaceChildren(metric("资料", state.summary.documents), metric("可检索片段", state.summary.chunks),
    metric("已向量化片段", state.summary.vectorized));
  jobStats(state.summary);
}

async function loadSummary(id = scope()) {
  const version = workspaceToken;
  const snapshot = await request(workspace(id, "/summary"));
  if (id !== scope() || version !== workspaceToken) return;
  state.summary = snapshot;
  updateBadges();
  renderInspector();
}

async function loadDocuments(id = scope()) {
  const version = workspaceToken;
  const docs = await request(workspace(id, "/documents"));
  if (id !== scope() || version !== workspaceToken) return;
  state.docs = docs;
  const existing = new Set(docs.filter(item => !item.retired).map(item => item.id));
  state.selection = new Set([...state.selection].filter(key => existing.has(key)));
  state.scoped = new Set([...state.scoped].filter(key => existing.has(key)));
  renderDocuments();
  renderInspector();
  renderScope();
  $("empty-workspace").hidden = id === "demo" || id === "graph-demo" || existing.size > 0;
}

async function loadMemorySettings(id = scope()) {
  const version = workspaceToken;
  const settings = await request(workspace(id, "/memory-settings"));
  if (id === scope() && version === workspaceToken) state.memorySettings = settings;
}

async function switchWorkspace(id, destination, record = "push") {
  const next = state.catalog.find(item => item.id === id);
  if (!next) return;
  const token = ++workspaceToken;
  ++threadToken;
  ++memoryToken;
  closeDialog();
  stopWatch();
  toggleInspector(false, false);
  $("history-panel").classList.remove("expanded");
  $("mobile-history").setAttribute("aria-expanded", "false");
  state.current = next;
  $("customer-select").textContent = "客户 · " + (customerFor(id) || "未分配");
  incidents.clear();
  wiki.clear();
  knowledgeGraph.clear();
  $("document-read").replaceChildren();
  $("report-page").replaceChildren();
  state.summary = {};
  state.thread = null;
  state.submitting = null;
  state.idempotency = null;
  state.docs = [];
  state.threadItems = [];
  state.jobItems = [];
  state.memoryItems = [];
  state.selection.clear();
  state.scoped.clear();
  state.inspecting = null;
  state.archived = false;
  $("question").value = "";
  $("thread-search").value = "";
  $("document-scope").replaceChildren();
  $("doc-filter").value = "";
  $("doc-category").value = "";
  $("doc-status").value = "active";
  $("search-query").value = "";
  $("search-hits").replaceChildren(el("p", "输入错误码、产品术语或关系问题后开始检索。", "empty"));
  $("memory-query").value = "";
  $("job-metrics-panel").hidden = true;
  $("scope").textContent = next.name;
  $("examples").hidden = id !== "demo";
  $("graph-example").hidden = id !== "graph-demo";
  $("upload-label").hidden = next.read_only;
  $("drop-area").hidden = next.read_only;
  saved("relaydesk-workspace", id);
  renderCatalog();
  renderThread();
  renderHistory(false);
  updateBadges();
  renderDocuments();
  const view = destination?.view || (state.view === "reports" ? "incidents" : state.view);
  const key = destination ? destination.key : view === "assistant" ? saved(`relaydesk-thread-${id}-${customerFor(id)}`) : null;
  const panel = destination?.panel || null;
  await setView(view, { key, panel, load: false, record });
  const opening = viewToken;
  await Promise.all([loadSummary(id), loadDocuments(id), loadMemorySettings(id), loadHistory()]);
  if (token === workspaceToken && opening === viewToken) await setView(view, { key, panel, record: null });
}

async function setView(view, {
  key = view === "assistant" ? state.thread?.id || saved(`relaydesk-thread-${scope()}-${customerFor(scope())}`) : null,
  panel = null, inspect, load = true, record = "push"
} = {}) {
  if (!Object.hasOwn(views, view)) return;
  const token = ++viewToken;
  const changed = state.view !== view || state.key !== key || state.panel !== panel;
  if (load && view === "assistant" && changed) ++threadToken;
  if (changed) closeDialog();
  if (state.view === "knowledge-graph" && view !== state.view) knowledgeGraph.close();
  detachReport?.();
  detachReport = null;
  const id = scope();
  state.view = view;
  state.key = key;
  state.panel = panel;
  if (id && record) {
    const hash = routeHash(id, view, key, panel);
    if (location.hash !== hash) {
      if (record === "replace") history.replaceState(null, "", hash);
      else history.pushState(null, "", hash);
    }
  }
  $("view-title").textContent = views[view];
  for (const item of Object.keys(views)) $(`view-${item}`).hidden = item !== view;
  for (const control of document.querySelectorAll("[data-view]")) {
    if (control.dataset.view === (view === "reports" ? "incidents" : view)) control.setAttribute("aria-current", "page");
    else control.removeAttribute("aria-current");
  }
  $("history-panel").hidden = view !== "assistant";
  $("mobile-history").hidden = view !== "assistant";
  if (view !== "assistant") {
    $("history-panel").classList.remove("expanded");
    $("mobile-history").setAttribute("aria-expanded", "false");
  }
  if (changed) window.scrollTo(0, 0);
  if (view === "documents") {
    $("documents-list").hidden = Boolean(key);
    $("document-read").hidden = !key;
    if (key && changed) $("document-read").replaceChildren(el("p", "正在加载资料…", "muted"));
  }
  if (!id || !load) return;
  const isCurrent = () => token === viewToken && id === scope();
  if (view === "incidents") {
    try { await (key ? incidents.open(key, panel) : incidents.board()); }
    catch (error) {
      if (!isCurrent()) return;
      if (!key) throw error;
      $("incident-detail").replaceChildren(button("← 返回看板", run(() => setView("incidents")), "quiet"),
        el("p", error.message, "empty"));
    }
  }
  if (view === "documents") {
    await Promise.all([loadDocuments(), loadSummary()]);
    if (key && isCurrent()) {
      const doc = state.docs.find(item => item.id === key);
      if (!doc) {
        $("document-read").replaceChildren(button("← 返回资料库", run(() => setView("documents")), "quiet"),
          el("p", "当前知识库找不到这份资料。", "empty"));
      } else {
        try {
          await documentPage(id, doc, {
            canEdit: !state.current.read_only, back: run(() => setView("documents")), isCurrent,
            refresh: async removed => {
              if (isCurrent()) await setView("documents", { key: removed ? null : key });
            }
          });
        } catch (error) {
          if (isCurrent()) $("document-read").replaceChildren(button("← 返回资料库", run(() => setView("documents")), "quiet"),
            el("p", error.message, "empty"));
        }
      }
    }
  }
  if (view === "wiki") {
    try { await wiki.open(key); }
    catch (error) {
      if (isCurrent()) $("wiki-page").replaceChildren(button(key ? "← 返回主题列表" : "重新加载",
        run(() => setView("wiki")), "quiet"), el("p", error.message, "empty"));
    }
  }
  if (view === "knowledge-graph") await knowledgeGraph.open(key);
  if (view === "reports" && key) {
    $("report-page").replaceChildren(el("p", "正在加载支持报告…", "muted"));
    try {
      await openReport(key, id, panel, {
        isCurrent,
        back: run(() => setView("incidents", { key })),
        navigate: version => setView("reports", { key, panel: version }),
        setWatch(stop) { detachReport?.(); detachReport = stop; },
        run,
      });
    } catch (error) {
      if (isCurrent()) $("report-page").replaceChildren(button("← 返回工单",
        run(() => setView("incidents", { key })), "quiet"), el("p", error.message, "empty"));
    }
  }
  if (view === "memories") {
    if (inspect) state.memoryStatus = inspect;
    await Promise.all([loadMemories(), loadSummary()]);
  }
  if (view === "jobs") await Promise.all([loadJobs(), loadSummary(), loadJobMetrics()]);
  if (view === "assistant") {
    if (key && state.thread?.id !== key) {
      stopWatch();
      state.thread = null;
      state.inspecting = null;
      renderThread();
      renderHistory();
      try { await openThread(key, false, panel ? Number(panel) : null); }
      catch (error) {
        if (!isCurrent()) return;
        if (error.status !== 404) throw error;
        saved(`relaydesk-thread-${id}-${customerFor(id)}`, null);
        await setView("assistant", { key: null, record: "replace" });
        notify("会话不存在，已返回助手。", true);
        return;
      }
    } else if (!key && state.thread) {
      ++threadToken;
      stopWatch();
      state.thread = null;
      state.inspecting = null;
      renderThread();
      renderHistory();
    }
    if (!isCurrent()) return;
    renderInspector();
    if (panel) requestAnimationFrame(() => $(`turn-${panel}`)?.scrollIntoView({ block: "start" }));
    else if (changed) scrollToLatest();
  }
}

async function loadHistory(append = false) {
  const id = scope();
  if (!id) return;
  const version = ++listToken;
  const params = new URLSearchParams({
    archived: state.archived, q: $("thread-search").value, limit: 25, offset: append ? state.threadItems.length : 0
  });
  const data = await request(workspace(id, `/threads?${params}`));
  if (version !== listToken || id !== scope()) return;
  state.threadItems = append ? [...state.threadItems, ...data.items] : data.items;
  renderHistory(data.more);
}

function renderHistory(more = !$("threads-more").hidden) {
  $("history-active").setAttribute("aria-pressed", String(!state.archived));
  $("history-archived").setAttribute("aria-pressed", String(state.archived));
  const nodes = state.threadItems.map(item => {
    const row = button("", run(() => { closeHistory(); return openThread(item.id); }), "");
    row.title = item.title;
    row.append(el("span", item.title), el("small", `${formatDate(item.updated_at)} · ${item.revision} 轮`));
    if (item.id === state.thread?.id) row.setAttribute("aria-current", "true");
    return row;
  });
  $("thread-list").replaceChildren(...(nodes.length ? nodes : [el("p", "暂无匹配会话", "history-empty")]));
  $("threads-more").hidden = !more;
}

async function openThread(threadId, navigate = true, revision = null) {
  if (navigate) {
    $("question").value = "";
    return setView("assistant", { key: threadId, panel: revision ? String(revision) : null });
  }
  const id = scope();
  const version = ++threadToken;
  const found = await request(workspace(id, `/threads/${threadId}`));
  if (version !== threadToken || id !== scope()) return;
  stopWatch();
  state.thread = found;
  state.inspecting = revision;
  state.idempotency = null;
  state.inspector = "evidence";
  saved(`relaydesk-thread-${id}-${customerFor(id)}`, found.id);
  renderThread();
  renderHistory();
  if (found.active_job) {
    const job = await request(workspace(id, `/jobs/${found.active_job}`));
    if (version === threadToken && id === scope() && state.thread?.id === found.id) watchTurn(id, found.id, job);
  }
}

async function newThread() {
  closeHistory();
  const id = scope();
  if (!id) return;
  const version = ++threadToken;
  const thread = await request(workspace(id, "/threads"), { method: "POST" });
  if (version !== threadToken || id !== scope()) return;
  stopWatch();
  state.thread = thread;
  state.archived = false;
  state.inspecting = null;
  state.inspector = "evidence";
  state.idempotency = null;
  $("question").value = "";
  saved(`relaydesk-thread-${id}-${customerFor(id)}`, thread.id);
  renderThread();
  await Promise.all([setView("assistant"), loadHistory(), loadSummary()]);
  $("question").focus();
}

function selectedTurn() {
  const turns = state.thread?.turns || [];
  return turns.find(turn => turn.revision === state.inspecting) || turns.at(-1);
}

const conversationActions = {
  inspect(turn) {
    state.inspecting = turn.revision;
    state.inspector = turn.result.kind === "memory_recall" || turn.result.kind === "memory_proposal" ? "memory" : "evidence";
    toggleInspector(true);
  },
  review: status => run(() => setView("memories", { inspect: status }))(),
  memoryJob: jobId => run(async () => {
    const id = scope();
    const threadId = state.thread?.id;
    const job = await request(workspace(id, `/jobs/${jobId}`));
    if (id !== scope() || threadId !== state.thread?.id) return;
    jobDialog(id, job, run(openThread), run(async () => {
      const thread = await request(workspace(id, `/threads/${threadId}`));
      if (id !== scope() || threadId !== state.thread?.id || state.thread.revision > thread.revision) return;
      state.thread = thread;
      renderThread();
      await loadSummary(id);
    }));
  })(),
  incident: run(incidents.capture),
  document: id => run(() => openDocument(id))(),
  documents: () => run(() => setView("documents"))()
};

function renderInspector() {
  for (const control of document.querySelectorAll("[data-inspector]")) {
    control.setAttribute("aria-pressed", String(control.dataset.inspector === state.inspector));
  }
  $("inspector-content").replaceChildren(...inspectorView(
    state.inspector, selectedTurn(), state.execution, state.summary, state.docs, conversationActions
  ));
}

function toggleInspector(open, moveFocus = true) {
  $("inspector").hidden = !open;
  $("view-assistant").classList.toggle("inspector-closed", !open);
  $("inspector-toggle").setAttribute("aria-expanded", String(open));
  if (!moveFocus) return;
  if (open) $("inspector-close").focus();
  else if (state.view === "assistant") $("inspector-toggle").focus();
}

function renderThread() {
  const thread = state.thread;
  $("thread-title").textContent = openingThread() ? "正在打开会话…" : thread?.title || views.assistant;
  $("thread-meta").textContent = thread ? `${thread.archived ? "已归档 · " : ""}${thread.revision} 轮问答 · ${formatDate(thread.updated_at)}`
    : "在当前知识库中查询客户问题。";
  $("rename-thread").hidden = !thread;
  $("archive-thread").hidden = !thread;
  $("archive-thread").textContent = thread?.archived ? "恢复会话" : "归档";
  $("turns").replaceChildren(...(thread?.turns || []).map(turn => turnElement(turn, scope(), thread, conversationActions)));
  renderProgress();
  renderInspector();
}

function renderProgress() {
  const pending = $("pending-turn");
  const execution = state.execution;
  const running = Boolean(execution && !execution.failed);
  const loading = openingThread();
  $("welcome").hidden = Boolean(loading || state.thread?.turns.length || execution);
  $("question").disabled = loading;
  $("send").disabled = Boolean(loading || !scope() || state.thread?.archived || running || state.submitting);
  $("ask").setAttribute("aria-busy", String(loading || running || Boolean(state.submitting)));
  $("archive-thread").disabled = running;
  pending.hidden = !execution;
  if (!execution) {
    pending.replaceChildren();
    return;
  }
  const card = el("article", undefined, "turn");
  const body = el("div", undefined, "answer progress-card");
  if (execution.question) card.append(el("p", execution.question, "user-turn"));
  const head = el("div", undefined, "answer-head");
  const step = execution.events.at(-1)?.stage;
  head.append(pill(execution.failed ? "未完成" : (stages[step] || "排队中"), execution.failed ? "warning" : "live"));
  body.append(head);
  if (execution.error) body.append(el("p", execution.error, "gap"));
  if (execution.failed) {
    body.append(button("把问题放回输入框", () => {
      $("question").value = execution.question || "";
      state.execution = null;
      renderProgress();
      $("question").focus();
    }, "quiet"));
  } else if (execution.disconnected) {
    body.append(button("重新连接", run(async () => {
      const status = await request(endpoint(`/jobs/${execution.id}`));
      watchTurn(scope(), state.thread.id, status);
    })));
  } else {
    body.append(el("p", "可在侧栏查看当前步骤，刷新后可继续追踪。"));
  }
  if (!execution.failed) {
    const id = scope();
    body.append(button("取消问答", run(async event => {
      const control = event.currentTarget;
      control.disabled = true;
      try {
        await request(workspace(id, `/jobs/${execution.id}`), { method: "PATCH", body: { action: "cancel" } });
        notify("已取消这轮问答。");
      } finally {
        control.disabled = false;
      }
    }), "quiet"));
  }
  card.append(body);
  pending.replaceChildren(card);
}

function scrollToLatest() {
  if (state.view !== "assistant") return;
  requestAnimationFrame(() => {
    const target = state.execution ? $("pending-turn") : $("turns").lastElementChild;
    target?.scrollIntoView({ block: "end" });
  });
}

function watchTurn(id, threadId, job) {
  detachWatch?.();
  const execution = { id: job.id, question: job.question || job.title, events: [], failed: false };
  state.execution = execution;
  state.inspector = "progress";
  state.inspecting = null;
  renderProgress();
  renderInspector();
  const isHere = () => scope() === id && state.thread?.id === threadId && state.execution === execution;
  detachWatch = watchJob(id, job.id, {
    stage(event) {
      if (!isHere()) return;
      execution.events.push(event);
      renderProgress();
      renderInspector();
    },
    error(error) {
      if (!isHere()) return;
      execution.disconnected = true;
      execution.error = error.message;
      renderProgress();
    },
    done: run(async result => {
      if (!isHere()) return;
      if (result.status === "succeeded") {
        let thread;
        try {
          thread = await request(workspace(id, `/threads/${threadId}`));
        } catch (error) {
          if (isHere()) {
            execution.disconnected = true;
            execution.error = "任务已完成，会话暂时无法读取。";
            renderProgress();
          }
          return;
        }
        if (!isHere()) return;
        state.thread = thread;
        const latest = thread.turns.at(-1);
        state.inspector = latest?.result?.kind?.startsWith("memory_") ? "memory" : "evidence";
        stopWatch();
        renderThread();
        scrollToLatest();
        await loadHistory();
      } else {
        execution.failed = true;
        execution.error = result.error || "任务已取消。";
        renderProgress();
        renderInspector();
      }
      await loadSummary(id);
    })
  });
  scrollToLatest();
}

async function sendQuestion() {
  if (openingThread() || state.submitting || (state.execution && !state.execution.failed) || state.thread?.archived || !scope()) return;
  const question = $("question").value.trim();
  if (question.length < 2) {
    notify("请输入至少两个字符。", true);
    return;
  }
  const id = scope();
  const marker = {};
  const version = threadToken;
  state.submitting = marker;
  renderProgress();
  try {
    let thread = state.thread;
    if (!thread) {
      thread = await request(workspace(id, "/threads"), { method: "POST" });
      if (id !== scope() || version !== threadToken) return;
      state.thread = thread;
      saved(`relaydesk-thread-${id}-${customerFor(id)}`, thread.id);
      if (state.view === "assistant") await setView("assistant", { key: thread.id, load: false, record: "replace" });
    }
    const payload = { question, quick: $("quick").checked, revision: thread.revision, mode: $("mode").value, document_ids: [...state.scoped].sort() };
    const identity = JSON.stringify([id, thread.id, payload]);
    if (state.idempotency?.identity !== identity) state.idempotency = { identity, key: randomKey() };
    const job = await request(workspace(id, `/threads/${thread.id}/runs`), {
      method: "POST", body: payload, key: state.idempotency.key
    });
    if (id !== scope() || version !== threadToken) return;
    if ($("question").value.trim() === question) $("question").value = "";
    state.idempotency = null;
    renderThread();
    watchTurn(id, thread.id, job);
    await Promise.all([loadHistory(), loadSummary()]);
  } catch (error) {
    if (error.status === 409 && id === scope() && state.thread) {
      const original = $("question").value;
      await openThread(state.thread.id, false);
      $("question").value = original;
    }
    throw error;
  } finally {
    if (state.submitting === marker) state.submitting = null;
    renderProgress();
  }
}

function renderScope() {
  const bar = $("document-scope");
  const docs = state.docs.filter(doc => state.scoped.has(doc.id));
  bar.hidden = !docs.length;
  bar.replaceChildren(...docs.map(doc => button(`${doc.label || doc.name} ×`, () => {
    state.scoped.delete(doc.id);
    renderScope();
    renderDocuments();
  }, "")));
}

function openDocument(id) {
  return setView("documents", { key: id });
}

function renderDocuments() {
  $("upload-label").hidden = !state.current || state.current.read_only;
  $("drop-area").hidden = $("upload-label").hidden;
  $("vector-start").hidden = !state.settings.vectors || !state.docs.some(doc => !doc.retired && doc.vectorized < doc.chunks);
  $("search-strategy").querySelector('[value="vector"]').disabled = !state.settings.vectors;
  documentTable(state.docs, state.selection, state.scoped, state.settings, {
    open: run(openDocument),
    select(id, selected) {
      if (selected && state.selection.size >= 20) notify("最多选择 20 份资料。", true);
      else if (selected) state.selection.add(id);
      else state.selection.delete(id);
      $("ask-selected").hidden = !state.selection.size;
      $("ask-selected").textContent = `提问选中资料（${state.selection.size}）`;
      if (selected && !state.selection.has(id)) renderDocuments();
    }
  });
}

async function sendFiles(files) {
  const id = scope();
  if (state.current.read_only || !files.length) return;
  const errors = [];
  let queued = 0;
  for (const file of files) {
    const body = new FormData();
    body.set("file", file);
    try {
      await request(workspace(id, "/jobs/uploads"), { method: "POST", body, key: randomKey() });
      queued += 1;
    } catch (error) { errors.push(`${file.name}：${error.message}`); }
  }
  if (id !== scope()) return;
  if (queued) await setView("jobs");
  notify([queued ? `${queued} 份资料已排队。` : "", ...errors].filter(Boolean).join(" "), Boolean(errors.length));
}

async function loadMemories(append = false) {
  const id = scope();
  const version = ++memoryToken;
  const params = new URLSearchParams({
    status: state.memoryStatus, q: $("memory-query").value, limit: 35, offset: append ? state.memoryItems.length : 0
  });
  for (const item of document.querySelectorAll("[data-memory]")) {
    item.setAttribute("aria-pressed", String(item.dataset.memory === state.memoryStatus));
  }
  const data = await request(workspace(id, `/memories?${params}`));
  if (id !== scope() || version !== memoryToken) return;
  state.memoryItems = append ? [...state.memoryItems, ...data.items] : data.items;
  memoryList(id, state.memoryItems, state.memoryStatus, {
    refresh: refreshMemory,
    source: run((threadId, revision) => openThread(threadId, true, revision)),
    review: run((item, action) => reviewMemory(id, item, action, refreshMemory))
  });
  $("memory-more").hidden = !data.more;
}

async function refreshMemory() {
  const id = scope();
  const threadId = state.thread?.id;
  const requests = [loadMemories(), loadSummary()];
  if (threadId) requests.push(request(workspace(id, `/threads/${threadId}`)));
  const [, , latest] = await Promise.all(requests);
  if (latest && id === scope() && latest.id === state.thread?.id) {
    state.thread = latest;
    renderThread();
  }
}

async function loadJobs(append = false) {
  const id = scope();
  const version = ++jobsToken;
  const params = new URLSearchParams({ limit: 30, offset: append ? state.jobItems.length : 0 });
  if ($("job-filter").value) params.set("status", $("job-filter").value);
  const data = await request(workspace(id, `/jobs?${params}`));
  if (id !== scope() || version !== jobsToken) return;
  state.jobItems = append ? [...state.jobItems, ...data.items] : data.items;
  jobTable(state.jobItems, {
    open: job => jobDialog(id, job, run(openThread)),
    change: async (job, action) => {
      await request(workspace(id, `/jobs/${job.id}`), { method: "PATCH", body: { action } });
      notify(action === "retry" ? "已重新排队。" : "任务已取消。");
      if (action === "retry" && scope() === id && job.kind === "turn" && job.subject === state.thread?.id) {
        const latest = await request(workspace(id, `/jobs/${job.id}`));
        if (scope() === id && job.subject === state.thread?.id) watchTurn(id, job.subject, latest);
      }
      await Promise.all([loadJobs(), loadSummary()]);
    }
  });
  $("jobs-more").hidden = !data.more;
}

async function loadJobMetrics() {
  const id = scope();
  const version = workspaceToken;
  const data = await request(workspace(id, "/jobs/metrics"));
  if (id === scope() && version === workspaceToken) jobMetrics(data);
}

$("workspace-select").addEventListener("change", run(() => switchWorkspace($("workspace-select").value)));
$("customer-select").addEventListener("click", run(async () => {
  const id = scope();
  const customers = await request(workspace(id, "/customers"));
  if (id !== scope()) return;
  const input = el("input");
  Object.assign(input, { name: "customer", value: customerFor(id), maxLength: 40,
    placeholder: "例如 C-1001，留空回到未分配", pattern: "[A-Za-z0-9_\\-]*" });
  const choices = el("datalist");
  choices.id = "customers";
  input.setAttribute("list", choices.id);
  for (const value of customers) choices.append(new Option(value, value));
  const hint = el("p", "输入或选择客户编号。会话和记忆按编号分开，资料库共享。切换会清空未发送内容。", "muted");
  showDialog("切换客户", "会话与记忆", dialogForm([hint, field("客户编号（字母、数字、下划线或短横线）", input), choices],
    "切换", async data => {
      sessionStorage.setItem("customer:" + id, data.get("customer"));
      await switchWorkspace(id, { view: state.view === "memories" ? "memories" : "assistant" }, "replace");
    }));
}));

$("workspace-add").addEventListener("click", () => showDialog("新建知识库", "",
  dialogForm([field("知识库名称", textInput("name", "", 40))], "创建知识库", async data => {
    const item = await request("/api/workspaces", { method: "POST", body: { name: data.get("name") } });
    state.catalog.push(item);
    await switchWorkspace(item.id);
    notify("知识库已创建。");
  })));
for (const control of document.querySelectorAll("[data-view]")) {
  control.addEventListener("click", run(() => setView(control.dataset.view)));
}
for (const control of document.querySelectorAll("[data-inspector]")) {
  control.addEventListener("click", () => { state.inspector = control.dataset.inspector; renderInspector(); });
}
$("inspector-toggle").addEventListener("click", () => toggleInspector($("inspector").hidden));
$("inspector-close").addEventListener("click", () => toggleInspector(false));
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("history-panel").classList.contains("expanded") && !$("dialog").open) {
    closeHistory();
    $("mobile-history").focus();
    return;
  }
  if (event.key === "Escape" && state.view === "assistant" && !$("inspector").hidden && !$("dialog").open) {
    toggleInspector(false);
  }
});
document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault();
  $("content").focus();
});
for (const control of document.querySelectorAll("[data-question]")) {
  control.addEventListener("click", run(() => {
    $("question").value = control.dataset.question;
    $("mode").value = control.dataset.mode || "lookup";
    return sendQuestion();
  }));
}
function closeHistory() {
  $("history-panel").classList.remove("expanded");
  $("mobile-history").setAttribute("aria-expanded", "false");
}
$("history-close").addEventListener("click", () => { closeHistory(); $("mobile-history").focus(); });
$("mobile-history").addEventListener("click", () => {
  toggleInspector(false, false);
  const expanded = document.querySelector(".history").classList.toggle("expanded");
  $("mobile-history").setAttribute("aria-expanded", String(expanded));
  if (expanded) $("thread-search").focus();
});
$("history-active").addEventListener("click", run(() => { state.archived = false; return loadHistory(); }));
$("history-archived").addEventListener("click", run(() => { state.archived = true; return loadHistory(); }));
$("thread-search").addEventListener("input", () => {
  clearTimeout(threadSearchTimer);
  threadSearchTimer = setTimeout(run(() => loadHistory()), 200);
});
$("threads-more").addEventListener("click", run(() => loadHistory(true)));
$("memory-more").addEventListener("click", run(() => loadMemories(true)));
$("jobs-more").addEventListener("click", run(() => loadJobs(true)));
$("new-thread").addEventListener("click", run(newThread));
$("rename-thread").addEventListener("click", () => {
  const thread = state.thread;
  const id = scope();
  if (!thread) return;
  showDialog("重命名会话", "", dialogForm([field("会话名称", textInput("title", thread.title, 70))], "保存名称", async data => {
    const updated = await request(workspace(id, `/threads/${thread.id}`), { method: "PATCH", body: { title: data.get("title") } });
    if (state.thread?.id === thread.id && scope() === id) {
      state.thread = updated;
      renderThread();
    }
    await loadHistory();
  }));
});
$("archive-thread").addEventListener("click", run(async () => {
  const thread = state.thread;
  const id = scope();
  if (!thread) return;
  const updated = await request(workspace(id, `/threads/${thread.id}`), { method: "PATCH", body: { archived: !thread.archived } });
  if (state.thread?.id === thread.id && scope() === id) {
    state.thread = updated;
    state.archived = Boolean(updated.archived);
    renderThread();
  }
  await Promise.all([loadHistory(), loadSummary()]);
}));
$("ask").addEventListener("submit", run(event => { event.preventDefault(); return sendQuestion(); }));
$("question").addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && !event.isComposing && event.key === "Enter") {
    event.preventDefault();
    $("ask").requestSubmit();
  }
});
$("attach").addEventListener("click", () => documentPicker(state.docs.filter(doc => !doc.retired), state.scoped,
  selection => { state.scoped = selection; renderScope(); renderDocuments(); }));
$("ask-selected").addEventListener("click", run(async () => {
  state.scoped = new Set(state.selection);
  renderScope();
  await setView("assistant");
  $("question").focus();
}));
$("doc-filter").addEventListener("input", renderDocuments);
$("doc-category").addEventListener("change", renderDocuments);
$("doc-status").addEventListener("change", renderDocuments);
$("empty-to-documents").addEventListener("click", run(() => setView("documents")));
$("upload").addEventListener("change", run(() => {
  const files = [...$("upload").files];
  $("upload").value = "";
  return sendFiles(files);
}));
for (const type of ["dragover", "dragleave", "drop"]) {
  $("drop-area").addEventListener(type, run(event => {
    event.preventDefault();
    $("drop-area").classList.toggle("dragging", event.type === "dragover");
    if (event.type === "drop") return sendFiles([...event.dataTransfer.files]);
  }));
}
$("vector-start").addEventListener("click", run(async () => {
  await request(endpoint("/jobs/vectors"), { method: "POST", key: randomKey() });
  await setView("jobs");
}));
$("search-form").addEventListener("submit", run(async event => {
  event.preventDefault();
  const id = scope();
  const params = new URLSearchParams({ q: $("search-query").value.trim(), strategy: $("search-strategy").value });
  $("search-hits").replaceChildren(el("p", "正在检索…", "muted"));
  const hits = await request(workspace(id, `/search?${params}`));
  if (id === scope()) {
    if (hits.strategy === "graph") graphResults(hits, $("search-hits"));
    else searchHits(hits);
  }
}));
for (const item of document.querySelectorAll("[data-memory]")) {
  item.addEventListener("click", run(() => {
    state.memoryStatus = item.dataset.memory;
    return loadMemories();
  }));
}
$("memory-query").addEventListener("input", () => {
  clearTimeout(memorySearchTimer);
  memorySearchTimer = setTimeout(run(() => loadMemories()), 200);
});
$("memory-add").addEventListener("click", () => editMemory(scope(), null, refreshMemory));
$("memory-settings").addEventListener("click", () => settingsDialog(scope(), state.memorySettings, state.settings.chat, loadMemorySettings));
$("job-filter").addEventListener("change", run(() => loadJobs()));
$("jobs-refresh").addEventListener("click", run(() => Promise.all([loadJobs(), loadSummary(), loadJobMetrics()])));

let checkingJobs = false;
setInterval(async () => {
  if (!scope() || document.hidden || checkingJobs || !(state.view === "jobs" || state.summary.active_jobs)) return;
  checkingJobs = true;
  try {
    const previous = state.summary.active_jobs;
    await loadSummary();
    if (state.view === "jobs" && state.jobItems.length <= 30) await loadJobs();
    if (state.view === "jobs" && previous !== state.summary.active_jobs) await loadJobMetrics();
    if (state.view === "documents" && previous !== state.summary.active_jobs) await loadDocuments();
  } catch {
    // Keep the last successful state on a temporary offline connection.
  } finally {
    checkingJobs = false;
  }
}, 2500);

run(async () => {
  try {
    const settings = await request("/api/workspaces");
    state.catalog = settings.workspaces;
    state.settings = settings;
    $("provider").textContent = [settings.chat_model, settings.embedding_model].filter(Boolean).join(" · ") || "本地证据模式";
    $("provider").classList.add("online");
    const requested = readRoute(location.hash);
    const valid = requested && state.catalog.some(item => item.id === requested.workspace);
    const preferred = saved("relaydesk-workspace");
    await switchWorkspace(valid ? requested.workspace : state.catalog.some(item => item.id === preferred)
      ? preferred : "demo", valid ? requested : undefined, "replace");
  } catch (error) {
    $("provider").textContent = "连接失败";
    throw error;
  }
})();

window.addEventListener("hashchange", run(async () => {
  const route = readRoute(location.hash);
  if (!scope()) return;
  if (!route || !state.catalog.some(item => item.id === route.workspace)) {
    await setView("assistant", { record: "replace" });
  } else if (route.workspace !== scope()) {
    await switchWorkspace(route.workspace, route, null);
  } else {
    await setView(route.view, { key: route.key, panel: route.panel, record: null });
  }
}));
