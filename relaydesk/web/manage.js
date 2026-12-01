import {
  $, button, categories, closeDialog, confirmAction, dialogForm, el, empty, field, formatDate, jobKinds, kinds,
  metric, notify, pill, showDialog, sourceRow, stageLine, statuses, table
} from "./ui.js";
import { showSource } from "./conversation.js";
import { request, watchJob, workspace } from "./transport.js";

function selectField(name, options, value) {
  const select = el("select");
  select.name = name;
  for (const [key, label] of Object.entries(options)) {
    const option = el("option", label);
    option.value = key;
    select.append(option);
  }
  select.value = value;
  return select;
}

export function textInput(name, value, maxLength, required = true) {
  const input = el("input");
  input.name = name;
  input.value = value;
  input.maxLength = maxLength;
  input.required = required;
  return input;
}

export function documentTable(items, selection, scoped, settings, actions) {
  const search = $("doc-filter").value.trim().toLowerCase();
  const category = $("doc-category").value;
  const status = $("doc-status").value;
  const rows = items.filter(doc => (status === "all" || doc.retired === (status === "retired")) &&
    (!category || category === doc.category) &&
    [doc.label, doc.name, ...doc.tags].join(" ").toLowerCase().includes(search)).map(doc => {
    const box = el("input");
    box.type = "checkbox";
    box.checked = selection.has(doc.id);
    box.disabled = doc.retired;
    box.setAttribute("aria-label", `选择 ${doc.label || doc.name}`);
    box.addEventListener("change", () => actions.select(doc.id, box.checked));
    const name = el("div");
    name.append(button(doc.label || doc.name, () => actions.open(doc.id), "text-button"));
    if (doc.label || doc.tags.length || doc.retired) name.append(el("p", [
      doc.label ? doc.name : "", ...doc.tags, doc.retired ? "已停用" : ""
    ].filter(Boolean).join(" · "), "muted"));
    const scope = scoped.has(doc.id) ? " · 已限定" : "";
    const index = settings.vectors ? `${doc.vectorized}/${doc.chunks} 已向量化` : `${doc.chunks} 个片段`;
    return [box, name, categories[doc.category] || categories.reference, index + scope];
  });
  $("document-table").replaceChildren(rows.length ? table(["选择", "文件", "类型", "索引"], rows)
    : empty(items.length ? "没有符合筛选条件的资料。" : "上传第一份资料后，可在这里预览、编辑和限定问答范围。"));
  $("ask-selected").hidden = !selection.size;
  $("ask-selected").textContent = `提问选中资料（${selection.size}）`;
}

export function searchHits(data) {
  const hits = $("search-hits");
  const backend = data.vector_backend ? `（${data.vector_backend === "pgvector" ? "pgvector" : "本地精确"}）` : "";
  const label = `关键词候选 ${data.lexical} · 向量候选 ${data.semantic}${backend}${data.degraded ? " · 向量降级" : ""}`;
  hits.replaceChildren(el("p", label, "muted"));
  if (!data.hits.length) hits.append(empty("没有匹配资料。"));
  for (const item of data.hits) {
    hits.append(sourceRow(item.label || item.name, `${item.location} · ${item.channels.join(" + ")}`, () => showSource(item)));
  }
}

export async function documentPage(id, doc, { canEdit, refresh, back, isCurrent }) {
  const path = workspace(id, `/documents/${doc.id}`);
  const details = await request(path);
  if (!isCurrent()) return;
  const header = el("header", undefined, "page-head reading-head");
  const heading = el("div");
  heading.append(el("h1", doc.label || doc.name),
    el("p", [doc.label && doc.name, `${details.chunks.length} 个片段`, doc.retired && "已停用"].filter(Boolean).join(" · ")));
  header.append(heading);
  const content = el("div", undefined, "panel document-content");
  for (const chunk of details.chunks) {
    const part = el("section");
    part.append(el("h3", chunk.location), el("p", chunk.text));
    content.append(part);
  }
  if (canEdit) {
    const controls = el("div", undefined, "button-row");
    controls.append(
      button("编辑资料属性", () => {
        const label = textInput("label", doc.label, 100, false);
        const category = selectField("category", categories, doc.category);
        const tags = textInput("tags", doc.tags.join("，"), 220, false);
        const form = dialogForm([field("显示名称", label), field("资料类型", category), field("标签（逗号分隔）", tags)],
          "保存资料属性", async data => {
            const body = { label: data.get("label"), category: data.get("category"),
              tags: [...new Set(data.get("tags").split(/[,，]/).map(value => value.trim()).filter(Boolean))] };
            await request(path, { method: "PATCH", body });
            notify("资料属性已保存。");
            await refresh();
          });
        showDialog("编辑资料属性", doc.name, form);
      }),
      button(doc.retired ? "恢复检索" : "停用检索", async () => {
        try {
          await request(path, { method: "PATCH", body: { retired: !doc.retired } });
          closeDialog();
          await refresh();
          notify(doc.retired ? "资料已恢复检索。" : "已停用资料，既有引用可继续核对。");
        } catch (error) { notify(error.message, true); }
      }),
      button("移除资料", () => confirmAction("移除资料",
        `「${doc.label || doc.name}」将从后续检索中移除。已有答复会保留引用快照。`,
        async () => {
          await request(path, { method: "DELETE" });
          notify("资料已移除。");
          await refresh(true);
        }, "确认移除"), "quiet")
    );
    header.append(controls);
  }
  $("document-read").replaceChildren(button("← 返回资料库", back, "quiet"), header, content);
}

export function documentPicker(docs, scoped, apply) {
  const selection = new Set(scoped);
  const content = el("div");
  const choices = el("div", undefined, "choices");
  for (const doc of docs) {
    const checkbox = el("input");
    checkbox.type = "checkbox";
    checkbox.checked = selection.has(doc.id);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked && selection.size >= 20) {
        checkbox.checked = false;
        count.textContent = "最多选择 20 份资料。";
      } else {
        if (checkbox.checked) selection.add(doc.id);
        else selection.delete(doc.id);
        count.textContent = `已选 ${selection.size} 份资料`;
      }
    });
    const choice = el("label", undefined, "choice");
    choice.append(checkbox, el("span", doc.label || doc.name));
    choices.append(choice);
  }
  if (!docs.length) choices.append(empty("当前知识库没有已入库资料。"));
  const count = el("p", `已选 ${selection.size} 份资料`, "muted");
  const controls = el("div", undefined, "dialog-footer");
  controls.append(button("清除限定", () => { apply(new Set()); closeDialog(); }, "quiet"),
    button("使用所选资料", () => { apply(selection); closeDialog(); }, "primary"));
  content.append(choices, count, controls);
  showDialog("限定问答资料", "本次答复只检索选中的文件", content);
}

function memoryForm(item, save) {
  const kind = selectField("kind", kinds, item?.kind || "fact");
  const title = textInput("title", item?.title || "", 70);
  const content = el("textarea");
  content.name = "content";
  content.required = true;
  content.maxLength = 600;
  content.value = item?.content || "";
  return dialogForm([field("类型", kind), field("标题", title), field("内容", content)], "保存记忆",
    data => save(Object.fromEntries(data)));
}

export function editMemory(id, item, refresh) {
  const form = memoryForm(item, async entry => {
    const path = workspace(id, item ? `/memories/${item.id}` : "/memories");
    await request(path, item ? { method: "PATCH", body: { revision: item.revision, entry } } : { method: "POST", body: entry });
    notify(item ? "记忆已更新。" : "已添加工作区记忆。");
    await refresh();
  });
  showDialog(item ? "编辑记忆" : "新增工作区记忆", item ? kinds[item.kind] : "", form);
}

export async function reviewMemory(id, item, action, refresh) {
  const path = workspace(id, `/memories/${item.id}`);
  const body = { revision: item.revision, action };
  const save = async () => {
    await request(path, { method: "PATCH", body });
    notify(action === "approve" ? "记忆已确认，会在后续会话中使用。" : "已忽略这条记忆建议。");
    await refresh();
  };
  try {
    await save();
  } catch (error) {
    if (action === "approve" && error.conflictingId) {
      confirmAction("替换同主题记忆", `确认使用「${item.title}」的新内容？旧内容会移入已替换记录。`,
        async () => { body.replace_id = error.conflictingId; await save(); }, "确认替换");
    } else {
      throw error;
    }
  }
}

export function memoryList(id, items, status, actions) {
  const container = $("memory-list");
  const origins = { manual: "手工添加", explicit: "对话指令", model: "模型建议" };
  if (!items.length) {
    container.replaceChildren(empty(status === "pending" ? "暂无待确认记忆。可在助手中试用「记住：标题 = 内容」。"
      : "当前没有匹配的记忆。"));
    return;
  }
  const cards = items.map(item => {
    const article = el("article", undefined, "memory-card");
    const header = el("header");
    header.append(el("h3", item.title), pill(kinds[item.kind], "blue"));
    const footer = el("footer");
    footer.append(el("span", `${origins[item.origin]} · ${formatDate(item.updated_at)}`, "muted"));
    if (item.source_thread) footer.append(button("来源会话", () => actions.source(item.source_thread, item.source_turn), "quiet"));
    if (item.status === "active" || item.status === "pending") {
      footer.append(button("编辑", () => editMemory(id, item, actions.refresh), "quiet"));
    }
    if (item.status === "pending") {
      footer.append(button("忽略", () => actions.review(item, "dismiss"), "quiet"),
        button("确认记忆", () => actions.review(item, "approve"), "primary"));
    } else {
      footer.append(button("删除", () => confirmAction("删除工作区记忆",
        `「${item.title}」会从后续会话的记忆检索中移除。`, async () => {
          await request(workspace(id, `/memories/${item.id}?revision=${item.revision}`), { method: "DELETE" });
          notify("记忆已删除。");
          await actions.refresh();
        }, "确认删除"), "quiet"));
    }
    article.append(header, el("p", item.content), footer);
    return article;
  });
  container.replaceChildren(...cards);
}

export function settingsDialog(id, settings, canModel, refresh) {
  const explicit = el("input");
  explicit.name = "remember_explicit";
  explicit.type = "checkbox";
  explicit.checked = settings.remember_explicit;
  const model = el("input");
  model.name = "suggest_with_model";
  model.type = "checkbox";
  model.checked = canModel && settings.suggest_with_model;
  model.disabled = !canModel;
  const note = el("p", canModel
    ? "开启模型建议后，工作区的用户消息会发送给所配置的聊天模型，以生成待确认记录。"
    : "配置聊天模型后，可以启用模型记忆建议。", "muted");
  showDialog("记忆策略", "仅应用于当前知识库",
    dialogForm([field("接受「记住」指令并生成待确认记录", explicit), field("从当前用户消息生成模型记忆建议", model), note],
      "保存策略", async data => {
        await request(workspace(id, "/memory-settings"), { method: "PUT", body: {
          remember_explicit: data.has("remember_explicit"), suggest_with_model: data.has("suggest_with_model")
        } });
        notify("记忆策略已保存。");
        await refresh();
      }));
}

export function jobStats(summary) {
  $("job-stats").replaceChildren(metric("排队与执行", summary.active_jobs),
    metric("已完成", summary.completed_jobs), metric("失败", summary.failed_jobs));
}

export function jobMetrics(data) {
  $("job-metrics-panel").hidden = !data.samples;
  const displayMs = value => value === null ? "—" : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`;
  $("job-metrics").replaceChildren(el("p", `最近 ${data.samples} 条完成或失败的任务。执行耗时统计最后一次尝试。`, "muted"),
    table(["类型", "样本", "失败", "排队中位数", "执行 P95"], data.groups.map(item =>
      [jobKinds[item.kind], item.count.toString(), item.failed.toString(),
        displayMs(item.queue_median_ms), displayMs(item.run_p95_ms)])));
}

const jobTone = { queued: "warning", running: "live", succeeded: "success", failed: "error", canceled: "" };

export function jobTable(items, actions) {
  const rows = items.map(job => {
    const action = el("div", undefined, "button-row");
    action.append(button("查看", () => actions.open(job), "quiet"));
    if (job.status === "failed") action.append(button("重试", () => actions.change(job, "retry")
      .catch(error => notify(error.message, true)), "quiet"));
    if (job.status === "queued" || job.status === "failed" ||
      (job.status === "running" && ["turn", "report", "memory", "wiki"].includes(job.kind))) {
      const confirm = job.kind === "turn" ? "取消后本轮不会写入会话。"
        : job.kind === "upload" ? "取消后会清理暂存的任务附件。"
        : job.kind === "wiki" ? "取消后会保留已核验的原文摘录。" : "取消后本次任务不会提交结果。";
      action.append(button("取消", () => confirmAction("取消任务", `取消「${job.title}」？${confirm}`,
        () => actions.change(job, "cancel"), "确认取消"), "quiet"));
    }
    const label = el("div");
    label.append(el("strong", job.title));
    if (job.error) label.append(el("p", job.error, "muted"));
    return [label, jobKinds[job.kind], pill(statuses[job.status], jobTone[job.status]), formatDate(job.updated_at), action];
  });
  $("job-table").replaceChildren(rows.length ? table(["任务", "类型", "状态", "最近更新", "操作"], rows)
    : empty("当前没有匹配的任务。"));
}

export function jobDialog(id, job, openThread, onDone) {
  const body = el("div");
  const status = pill(statuses[job.status], jobTone[job.status]);
  const message = el("p", job.error || "", "muted");
  const events = el("ol", undefined, "stage-list");
  const controls = el("div", undefined, "dialog-footer");
  if (job.kind === "turn" && job.subject) controls.append(button("打开会话", () => { closeDialog(); openThread(job.subject); }));
  body.append(status, message, events, controls);
  const stop = watchJob(id, job.id, {
    stage: event => events.append(el("li", stageLine(event))),
    done: item => {
      status.textContent = statuses[item.status];
      status.className = `pill ${jobTone[item.status]}`;
      message.textContent = item.error || item.result?.notice || "";
      onDone?.();
    },
    error: error => { message.textContent = error.message; }
  });
  showDialog(job.title, jobKinds[job.kind], body, stop);
}
