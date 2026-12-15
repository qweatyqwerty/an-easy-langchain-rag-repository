export const $ = id => document.getElementById(id);
export const kinds = { fact: "工作区事实", preference: "答复偏好", alias: "术语" };
export const categories = { reference: "资料", runbook: "排查手册", faq: "FAQ", incident: "工单复盘", release: "版本发布" };
export const statuses = { queued: "排队中", running: "执行中", succeeded: "已完成", failed: "失败", canceled: "已取消" };
export const jobKinds = { upload: "文档入库", turn: "助手问答", vectors: "向量索引", report: "支持报告",
  memory: "记忆提炼", wiki: "Wiki 编译" };
export const stages = {
  queued: "进入队列", running: "开始执行", retrying: "等待自动重试", failed: "执行失败", succeeded: "执行完成",
  canceled: "已取消", extract: "读取和切分文档", indexed: "写入知识库", embedding: "生成向量",
  plan: "拆解问题", retrieve: "检索证据", refine: "改写查询", compose: "组织答复", verify: "核对引文",
  abstain: "证据不足", memory_recall: "查找工作区记忆", memory_suggestion: "整理记忆建议",
  report_section: "报告章节", graph_search: "查找关系路径", wiki_extract: "提炼资料", wiki_topic: "整理主题"
};
const methods = { extractive: "原文摘录", fallback: "本地回退", model: "模型", aliases: "术语扩展",
  generated: "生成", reused: "沿用", graph_fallback: "转入混合检索" };
let toastTimer;
let dialogCleanup = null;

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function button(text, action, className = "secondary") {
  const node = el("button", text, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

export function pill(text, className = "") {
  return el("span", text, `pill ${className}`);
}

export function metric(label, number) {
  const node = el("div", undefined, "metric");
  node.append(el("span", label), el("strong", String(number ?? "—")));
  return node;
}

export function formatDate(timestamp) {
  if (!timestamp) return "";
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? "" : new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false
  }).format(date);
}

export function empty(text) {
  return el("p", text, "empty");
}

export function sourceRow(title, location, action) {
  const row = button("", action, "source-row");
  row.append(el("strong", title), el("small", location));
  return row;
}

export function table(columns, rows) {
  const wrapper = el("div", undefined, "table-wrap");
  const content = el("table", undefined, "data-table");
  const head = el("thead");
  const header = el("tr");
  for (const label of columns) {
    const field = el("th", label);
    field.scope = "col";
    header.append(field);
  }
  head.append(header);
  const body = el("tbody");
  for (const line of rows) {
    const row = el("tr");
    for (const value of line) {
      const cell = el("td");
      cell.append(value);
      row.append(cell);
    }
    body.append(row);
  }
  content.append(head, body);
  wrapper.append(content);
  return wrapper;
}

export function notify(message, error = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.toggle("error", error);
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4200);
}

export function showDialog(title, kicker, body, cleanup = null) {
  if (dialogCleanup) dialogCleanup();
  dialogCleanup = cleanup;
  const dialog = $("dialog");
  $("dialog-title").textContent = title;
  $("dialog-kicker").textContent = kicker;
  $("dialog-body").replaceChildren(body);
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}

export function closeDialog() {
  if (dialogCleanup) dialogCleanup();
  dialogCleanup = null;
  if ($("dialog").open) $("dialog").close();
}

$("dialog-close").addEventListener("click", closeDialog);
$("dialog").addEventListener("close", () => {
  if (!$("dialog").open && dialogCleanup) {
    dialogCleanup();
    dialogCleanup = null;
  }
});

export function dialogForm(fields, label, save) {
  const form = el("form");
  const error = el("p", "", "dialog-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const footer = el("div", undefined, "dialog-footer");
  const submit = el("button", label, "primary");
  submit.type = "submit";
  footer.append(button("取消", closeDialog, "secondary"), submit);
  form.append(...fields, error, footer);
  form.addEventListener("submit", async onSubmit => {
    onSubmit.preventDefault();
    submit.disabled = true;
    error.hidden = true;
    try {
      await save(new FormData(form));
      if (form.isConnected) closeDialog();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

export function field(label, input) {
  const wrapper = el("label");
  wrapper.append(el("span", label), input);
  if (input.type === "checkbox") wrapper.className = "checkbox";
  return wrapper;
}

export function confirmAction(title, message, action, label = "确认") {
  const description = el("p", message, "muted");
  const form = dialogForm([description], label, action);
  form.querySelector("[type=submit]").classList.add("danger");
  showDialog(title, "", form);
}

export function stageLine(record) {
  const stage = record.stage || record.step;
  const data = record.details || record;
  const parts = [stages[stage] || stage];
  if (data.queries?.length) parts.push(data.queries.join(" / "));
  if (data.retrieval) {
    for (const count of data.retrieval) {
      const backend = count.vector_backend ? `（${count.vector_backend === "pgvector" ? "pgvector" : "本地精确"}）` : "";
      const wiki = count.wiki ? ` · Wiki ${count.wiki}` : "";
      const graph = count.graph ? ` · GraphRAG ${count.graph}` : "";
      parts.push(`BM25 ${count.bm25} · 向量 ${count.vector}${backend}${wiki}${graph} · 候选 ${count.selected}${count.degraded ? " · 向量降级" : ""}`);
    }
  }
  for (const row of data.retrieval || []) for (const path of row.paths || []) parts.push(path.join(" → "));
  if (data.method) parts.push(data.method === "cache" ? "命中已核验答复缓存" : methods[data.method] || data.method);
  if (data.section) parts.push(data.section);
  if (data.claims !== undefined) parts.push(`通过 ${data.claims}，移除 ${data.dropped}`);
  if (data.source_conditions) parts.push(`原文条件 ${data.source_conditions} 条`);
  if (data.matched !== undefined) parts.push(`匹配 ${data.matched} 条`);
  if (data.semantic) parts.push(`语义记忆 ${data.semantic} 条`);
  if (data.paths !== undefined) parts.push(`找到 ${data.paths} 条可核查路径`);
  if (data.processed !== undefined) parts.push(`已读取 ${data.processed} 个片段`);
  if (data.attempt) parts.push(`第 ${data.attempt} 次${data.recovered ? "（恢复执行）" : ""}`);
  if (data.indexed !== undefined) parts.push(`已索引 ${data.indexed}，剩余 ${data.remaining}`);
  if (data.message) parts.push(data.message);
  if (data.ms !== undefined) parts.push(`${data.ms} ms`);
  return parts.join(" · ");
}
