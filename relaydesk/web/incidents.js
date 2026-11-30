import { $, button, closeDialog, dialogForm, el, empty, field, formatDate, metric, notify, pill, showDialog } from "./ui.js";
import { textInput } from "./manage.js";
import { showSource } from "./conversation.js";
import { request, workspace } from "./transport.js";

const labels = { open: "待分诊", investigating: "排查中", monitoring: "观察中", resolved: "已解决" };
const tones = { open: "", investigating: "blue", monitoring: "warning", resolved: "success" };
const transition = {
  open: [["investigating", "开始排查"]],
  investigating: [["monitoring", "进入观察"], ["resolved", "解决工单"]],
  monitoring: [["investigating", "恢复排查"], ["resolved", "解决工单"]],
  resolved: [["investigating", "重新打开"]]
};
const fieldLabels = { title: "标题", severity: "优先级", owner: "处理人", impact: "影响范围",
  next_update: "下次更新", resolution: "处理结果" };

function options(name, values, value) {
  const input = el("select");
  input.name = name;
  for (const [key, title] of values) {
    const option = el("option", title);
    option.value = key;
    input.append(option);
  }
  input.value = value;
  return input;
}

function area(name, value, limit = 2000, required = false) {
  const input = el("textarea");
  Object.assign(input, { name, value, maxLength: limit, required });
  return input;
}

function caseFields(record = {}) {
  const due = el("input");
  due.type = "datetime-local";
  due.name = "next_update";
  if (record.next_update) {
    const date = new Date(record.next_update);
    due.value = new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }
  return [
    field("标题", textInput("title", record.title || "", 90)),
    field("优先级", options("severity", ["p1", "p2", "p3", "p4"].map(key => [key, key.toUpperCase()]), record.severity || "p3")),
    field("处理人", textInput("owner", record.owner || "", 60, false)),
    field("下次更新（本地时间）", due),
    field("影响范围", area("impact", record.impact || ""))
  ];
}

function formValues(data) {
  const fields = Object.fromEntries(data);
  if ("next_update" in fields) fields.next_update = fields.next_update ? new Date(fields.next_update).toISOString() : null;
  return fields;
}

function panel(title, action) {
  const section = el("section", undefined, "panel incident-panel");
  const head = el("div", undefined, "panel-head");
  head.append(el("h2", title));
  if (action) head.append(action);
  const body = el("div", undefined, "incident-panel-body");
  section.append(head, body);
  return [section, body];
}

function timelineText(event) {
  const detail = event.details;
  if (event.kind === "created") return "新建工单";
  if (event.kind === "transition") return `${labels[detail.from]} → ${labels[detail.to]}`;
  if (event.kind === "updated") return `更新${detail.fields.map(key => fieldLabels[key]).join("、")}`;
  if (event.kind === "evidence") return `关联第 ${detail.revision} 轮答复`;
  if (event.kind === "check_added") return `新增检查项 · ${detail.title}`;
  if (event.kind === "check_changed") return `${detail.done ? "完成检查" : "重新核对"} · ${detail.title}`;
  if (event.kind === "published") return `发布复盘 · ${detail.title}`;
  return detail.text;
}

function labelLink(label, href) {
  const link = el("a", label, "secondary");
  link.href = href;
  link.download = "";
  return link;
}

export function mountIncidents({ scope, active, readOnly, navigate, report, openThread, openDocument, run }) {
  let current = null;
  let currentPanel = null;
  let generation = 0;
  let items = [];
  let filterKey = "";

  function clear() {
    generation++;
    current = null;
    currentPanel = null;
    items = [];
    filterKey = "";
    $("incident-query").value = "";
    $("incident-status").value = "";
    $("incident-lanes").replaceChildren();
    $("incident-detail").replaceChildren();
    $("incident-metrics").replaceChildren();
  }

  async function board(append = false) {
    const workspaceId = scope();
    const serial = ++generation;
    current = null;
    $("incident-board").hidden = false;
    $("incident-detail").hidden = true;
    const q = $("incident-query").value.trim();
    const filter = $("incident-status").value;
    const nextFilter = JSON.stringify([q, filter]);
    append = append && nextFilter === filterKey;
    const params = new URLSearchParams({ q, offset: append ? items.length : 0 });
    if (filter) params.set("status", filter);
    $("incident-more").disabled = true;
    try {
      const data = await request(workspace(workspaceId, `/incidents?${params}`));
      if (serial !== generation || workspaceId !== scope() || !active()) return;
      items = append ? [...items, ...data.items] : data.items;
      filterKey = nextFilter;
      $("incident-metrics").replaceChildren(metric("进行中", Object.keys(labels).filter(key => key !== "resolved")
        .reduce((sum, key) => sum + (data.counts[key] || 0), 0)), metric("超出更新时间", data.overdue),
      metric("已解决", data.counts.resolved || 0));
      const lanes = Object.keys(labels).filter(key => !filter || filter === key).map(key => {
        const lane = el("section", undefined, "incident-lane");
        const head = el("h2", labels[key]);
        const records = items.filter(item => item.status === key);
        head.append(pill(records.length, tones[key]));
        lane.append(head);
        for (const item of records) {
          const card = button("", run(() => navigate(item.id)), "incident-card");
          const top = el("span", undefined, "incident-card-top");
          top.append(el("span", item.code), pill(item.severity.toUpperCase(), item.severity === "p1" ? "error" : "blue"));
          const overdue = key !== "resolved" && item.next_update && new Date(item.next_update).getTime() < Date.now();
          card.append(top, el("strong", item.title),
            el("small", `${item.owner || "待分配"} · ${item.pending} 项待核对`));
          if (item.next_update && key !== "resolved") {
            card.append(el("small", `${overdue ? "已超时" : "下次更新"} · ${formatDate(item.next_update)}`, overdue ? "incident-overdue" : ""));
          }
          lane.append(card);
        }
        if (!records.length) lane.append(el("p", "暂无工单", "muted"));
        return lane;
      });
      $("incident-lanes").replaceChildren(...lanes);
      $("incident-more").hidden = !data.more;
    } finally {
      $("incident-more").disabled = false;
    }
  }

  async function open(incidentId, panel = null) {
    const id = scope();
    const serial = ++generation;
    $("incident-board").hidden = true;
    $("incident-detail").hidden = false;
    $("incident-detail").replaceChildren(el("p", "正在加载工单…", "muted"));
    const record = await request(workspace(id, `/incidents/${incidentId}`));
    if (serial === generation && id === scope() && active(incidentId, panel)) render(record, id, panel);
  }

  async function mutate(record, id, suffix, method, body) {
    try {
      const next = await request(workspace(id, `/incidents/${record.id}${suffix}`), {
        method, body: { revision: record.revision, ...body }
      });
      if (id === scope() && active(record.id, currentPanel) && current?.id === record.id &&
        current.revision <= next.revision) render(next, id, currentPanel);
    } catch (error) {
      if (error.status === 409 && id === scope() && active(record.id, currentPanel) && current?.id === record.id) {
        await open(record.id, currentPanel);
      }
      throw error;
    }
  }

  function finish(record, id) {
    showDialog("解决工单", record.code, dialogForm(
      [field("处理结果", area("resolution", record.resolution, 2000, true))], "标为已解决",
      data => mutate(record, id, "", "PATCH", { status: "resolved", resolution: data.get("resolution") })
    ));
  }

  async function draft(record, id) {
    const item = await request(workspace(id, `/incidents/${record.id}/postmortem`));
    if (id !== scope() || current?.id !== record.id || !active(record.id, currentPanel)) return;
    const notice = el("p", "请核对正文，再将复盘加入当前知识库。发布新版会停用先前由该工单生成的资料。", "muted");
    const editor = area("content", item.content, 12000, true);
    editor.rows = 12;
    showDialog("审核并发布复盘", record.code,
      dialogForm([notice, field("知识库标题", textInput("title", item.title, 90)), field("Markdown 正文", editor)],
        "确认发布", async data => {
          await mutate({ ...record, revision: item.revision }, id, "/postmortem", "POST", Object.fromEntries(data));
          notify("复盘已进入当前知识库，可立即检索。");
        }));
  }

  function render(record, id, tab) {
    current = record;
    currentPanel = tab;
    $("incident-board").hidden = true;
    const detail = $("incident-detail");
    detail.hidden = false;
    const back = button("← 返回看板", run(() => navigate()), "quiet");
    const header = el("header", undefined, "page-head incident-detail-head");
    const title = el("div");
    title.append(el("p", record.code, "incident-code"), el("h1", record.title));
    const controls = el("div", undefined, "button-row");
    controls.append(button("支持报告", run(() => report(record.id))),
      labelLink("下载交接单", workspace(id, `/incidents/${record.id}/handoff`)),
      button("编辑工单", () => {
        showDialog("编辑工单", record.code, dialogForm([
          ...caseFields(record), field("处理结果", area("resolution", record.resolution))
        ], "保存", data => mutate(record, id, "", "PATCH", formValues(data))));
      }));
    for (const [status, text] of transition[record.status]) {
      controls.append(button(text, status === "resolved" ? () => finish(record, id)
        : run(() => mutate(record, id, "", "PATCH", { status })), "primary"));
    }
    header.append(title, controls);
    const wrapped = el("div", undefined, "incident-meta");
    wrapped.append(pill(labels[record.status], tones[record.status]), pill(record.severity.toUpperCase(), "blue"),
      el("span", record.owner || "待分配"), el("span", record.next_update ? `下次更新 ${formatDate(record.next_update)}` : "更新待安排"));
    const tabs = el("nav", undefined, "segment section-nav");
    tabs.setAttribute("aria-label", "工单详情分区");
    for (const [key, label] of [[null, "排查"], ["evidence", "证据"], ["timeline", "动态"], ["publication", "复盘"]]) {
      const control = button(label, run(() => navigate(record.id, key)));
      control.setAttribute("aria-current", key === tab ? "page" : "false");
      tabs.append(control);
    }
    const stack = el("div", undefined, "incident-stack reading-content");
    detail.replaceChildren(back, header, wrapped, tabs, stack);
    if (!tab) {
      renderInvestigation(record, id, stack);
    } else if (tab === "evidence") {
      renderEvidence(record, stack);
    } else if (tab === "timeline") {
      renderTimeline(record, id, stack);
    } else {
      renderPublication(record, id, stack);
    }
  }

  function renderInvestigation(record, id, stack) {
    const [summary, summaryBody] = panel("影响与处理结果");
    summaryBody.append(el("h3", "影响范围"), el("p", record.impact || "待核对"),
      el("h3", "处理结果"), el("p", record.resolution || "待填写"));
    stack.append(summary);

    const [checklist, checkBody] = panel("排查清单", button("＋ 添加检查项", () => {
      showDialog("添加检查项", record.code, dialogForm([field("检查内容", area("title", "", 900, true))],
        "添加", data => mutate(record, id, "/checks", "POST", { title: data.get("title") })));
    }));
    for (const item of record.checks) {
      const box = el("input");
      box.type = "checkbox";
      box.checked = item.done;
      box.addEventListener("change", run(async () => {
        box.disabled = true;
        try { await mutate(record, id, `/checks/${item.id}`, "PATCH", { done: box.checked }); }
        catch (error) { box.checked = item.done; throw error; }
        finally { box.disabled = false; }
      }));
      const row = el("div", undefined, "incident-check");
      row.append(field(item.title, box));
      if (item.source) row.append(button("原文", () => showSource(item.source), "quiet"));
      checkBody.append(row);
    }
    if (!record.checks.length) checkBody.append(el("p", "暂无检查项。", "muted"));
    stack.append(checklist);
  }

  function renderEvidence(record, stack) {
    const [evidence, evidenceBody] = panel("答复证据");
    for (const item of record.evidence) {
      const group = el("details", undefined, "incident-evidence");
      group.append(el("summary", item.question));
      for (const claim of item.claims) {
        group.append(el("p", claim.text));
        for (const source of claim.sources) {
          group.append(button(`${source.name} · ${source.location}`, () => showSource(source), "citation"));
        }
      }
      for (const gap of item.gaps) group.append(el("p", gap, "gap"));
      group.append(button("打开来源会话", run(() => openThread(item.thread_id, item.revision)), "quiet"));
      evidenceBody.append(group);
    }
    if (!record.evidence.length) evidenceBody.append(el("p", "可从助手答复关联资料和出处。", "muted"));
    stack.append(evidence);
  }

  function renderTimeline(record, id, stack) {
    const [timeline, timelineBody] = panel("排查时间线", button("＋ 记录进展", () => {
      showDialog("记录进展", record.code, dialogForm([field("进展", area("text", "", 2000, true))],
        "保存记录", data => mutate(record, id, "/notes", "POST", { text: data.get("text") })));
    }));
    const events = el("ol", undefined, "incident-timeline");
    const appendEvents = page => {
      for (const event of page.items) {
        const row = el("li");
        row.append(el("time", formatDate(event.created_at)), el("p", timelineText(event)));
        events.append(row);
      }
      if (page.before) {
        const more = button("加载更早记录", run(async () => {
          more.disabled = true;
          try {
            const next = await request(workspace(id, `/incidents/${record.id}/timeline?before=${page.before}`));
            more.remove();
            appendEvents(next);
          } finally { more.disabled = false; }
        }), "quiet");
        timelineBody.append(more);
      }
    };
    timelineBody.append(events);
    appendEvents(record.timeline);
    stack.append(timeline);
  }

  function renderPublication(record, id, stack) {
    const canPublish = record.status === "resolved" && !readOnly();
    const [publication, publicationBody] = panel("知识库复盘", canPublish
      ? button("审核复盘", run(() => draft(record, id))) : null);
    for (const item of record.publications) {
      const row = el("div", undefined, "incident-publication");
      row.append(el("p", item.title), pill(!item.document_id ? "资料已移除" : item.retired ? "已停用" : "已发布",
        item.document_id && !item.retired ? "success" : ""));
      if (item.document_id) row.append(button("查看资料", run(() => openDocument(item.document_id)), "quiet"));
      publicationBody.append(row);
    }
    if (!record.publications.length) publicationBody.append(el("p",
      readOnly() ? "我的知识库和自建知识库支持发布复盘。"
        : record.status === "resolved" ? "审核确认后即可加入当前知识库。" : "解决工单后可生成复盘草稿。", "muted"));
    stack.append(publication);
  }

  async function create(source, question = "") {
    const id = scope();
    if (!id) return;
    let selected = null;
    const fields = caseFields({ title: question.slice(0, 90).replace(/\s+/g, " ") });
    let existing;
    if (source) {
      const data = await request(workspace(id, "/incidents?limit=60"));
      if (id !== scope()) return;
      existing = options("existing", [["", "新建工单"], ...data.items.map(item => [item.id, `${item.code} ${item.title}`])], "");
      fields.unshift(field("保存方式", existing));
      existing.addEventListener("change", () => {
        selected = data.items.find(item => item.id === existing.value);
        for (const wrapper of fields.slice(1)) {
          wrapper.hidden = Boolean(selected);
          wrapper.querySelector("input, textarea, select").disabled = Boolean(selected);
        }
      });
    }
    let fingerprint, key;
    showDialog(source ? "记录答复到工单" : "新建工单", "", dialogForm(fields, "保存工单", async data => {
      let record;
      if (selected) {
        record = await request(workspace(id, `/incidents/${selected.id}/evidence`),
          { method: "POST", body: { revision: selected.revision, source } });
      } else {
        const body = formValues(data);
        delete body.existing;
        if (source) body.source = source;
        const currentInput = JSON.stringify(body);
        if (fingerprint !== currentInput) {
          fingerprint = currentInput;
          key = crypto.randomUUID();
        }
        record = await request(workspace(id, "/incidents"), { method: "POST", body, key });
      }
      if (id !== scope()) return;
      await navigate(record.id);
      if (id === scope() && active(record.id, null)) {
        notify(selected ? "已关联答复证据。" : "工单已创建。");
      }
      closeDialog();
    }));
  }

  $("incident-add").addEventListener("click", run(() => create()));
  $("incident-filters").addEventListener("submit", run(event => { event.preventDefault(); return board(); }));
  $("incident-status").addEventListener("change", run(() => board()));
  $("incident-more").addEventListener("click", run(() => board(true)));
  return { board, open, clear, capture: (thread, turn) => create({ thread_id: thread.id, revision: turn.revision }, turn.question) };
}
