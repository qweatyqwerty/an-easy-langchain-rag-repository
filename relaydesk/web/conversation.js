import { button, el, kinds, notify, pill, showDialog, sourceRow, stageLine } from "./ui.js";
import { workspace } from "./transport.js";

const answerStatus = {
  answered: ["有资料支持", "success"],
  partial: ["部分有资料支持", "warning"],
  insufficient: ["证据不足", "warning"]
};
const memoryState = { active: "已确认", pending: "待确认", replaced: "已替换", dismissed: "已忽略", removed: "已删除" };
const memoryProcessing = { queued: "记忆提炼已排队。", running: "正在后台提炼记忆。", failed: "记忆提炼失败，可在任务中重试。",
  canceled: "记忆提炼已取消。" };

function replyDraft() {
  const details = el("details", undefined, "reply");
  const draft = "您好，我们已收到您的反馈。\n\n已确认的影响：[填写模块和影响范围]\n正在核对：[填写已执行的检查及结果]\n下次更新：[填写时间与时区]\n\n感谢您的耐心等待。";
  const copy = button("复制模板", async () => {
    try {
      await navigator.clipboard.writeText(draft);
      notify("客户更新模板已复制。");
    } catch {
      notify("无法访问剪贴板，可以手动选中模板。", true);
    }
  });
  details.append(el("summary", "客户更新模板"), el("p", draft), copy);
  return details;
}

function memoryNote(memory) {
  const note = el("section", undefined, "memory-note");
  note.append(el("h3", memory.title), el("p", memory.content), pill(kinds[memory.kind]));
  return note;
}

export function showSource(source) {
  const paragraph = el("p");
  const start = source.quote ? source.text.indexOf(source.quote) : -1;
  if (start < 0) paragraph.textContent = source.text;
  else paragraph.append(source.text.slice(0, start), el("mark", source.quote),
    source.text.slice(start + source.quote.length));
  showDialog(source.label || source.name, source.location, paragraph);
}

export function stageList(records) {
  const list = el("ol", undefined, "stage-list");
  for (const record of records) list.append(el("li", stageLine(record)));
  return list;
}

export function turnElement(turn, id, thread, actions) {
  const { question, result, revision } = turn;
  const wrapper = el("article", undefined, "turn");
  wrapper.id = `turn-${revision}`;
  const answer = el("div", undefined, "answer");
  const header = el("div", undefined, "answer-head");
  const isRecall = result.kind === "memory_recall";
  const isProposal = result.kind === "memory_proposal";
  const title = isRecall ? "客户记忆" : isProposal ? "记忆建议"
    : result.kind === "official_search" ? "Apple 官网查询" : result.mode === "triage" ? "工单排查" : result.graph_paths ? "关系路径"
    : result.mode === "wiki" ? "Wiki 问答" : "知识答复";
  const status = answerStatus[result.status] || answerStatus.insufficient;
  header.append(el("h2", title));
  if (!isProposal && !isRecall) header.append(pill(...status));
  const controls = el("div", undefined, "answer-actions");
  controls.append(button("在侧栏查看", () => actions.inspect(turn), "quiet"));
  if (revision && result.claims?.some(claim => claim.sources.length)) {
    controls.append(button("记录到工单", () => actions.incident(thread, turn), "quiet"));
  }
  if (!isProposal && revision) {
    const exportLink = el("a", "下载笔记", "quiet");
    exportLink.href = workspace(id, `/threads/${thread.id}/notes/${revision}`);
    exportLink.download = `qingda-turn-${revision}.md`;
    controls.append(exportLink);
  }
  header.append(controls);
  answer.append(header);
  if (result.kind === "official_search" && /^https:\/\/www\.apple\.com\.cn\/shop\/buy-(mac|ipad|iphone)$/.test(result.url)) {
    const link = el("a", "打开 Apple 中国官网核对", "citation");
    Object.assign(link, { href: result.url, target: "_blank", rel: "noopener noreferrer" });
    answer.append(link);
  }
  for (const [index, claim] of (result.claims || []).entries()) {
    const section = el("div", undefined, "claim");
    const numbered = Boolean(result.graph_paths?.length) || result.mode === "triage" || result.answer_style === "checklist";
    const condition = claim.kind === "source_condition";
    if (condition) section.append(pill("原文条件", "blue"));
    section.append(el("p", numbered && !condition ? `${index + 1}. ${claim.text}` : claim.text));
    for (const source of claim.sources) {
      section.append(button(`${source.name} · ${source.location}`, () => showSource(source), "citation"));
    }
    answer.append(section);
  }
  for (const memory of result.memory_notes || []) answer.append(memoryNote(memory));
  if (result.memory_background?.length) {
    const background = el("details", undefined, "memory-background");
    background.open = result.status === "insufficient";
    background.append(el("summary", "相关工作区事实"), ...result.memory_background.map(memoryNote));
    answer.append(background);
  }
  if (result.memory_proposal) {
    const proposal = result.memory_proposal;
    const status = proposal.current_status || proposal.status;
    const note = el("div", undefined, "notice");
    note.append(el("span", status === "pending" ? `「${proposal.title}」已列入待确认。它会在确认后用于新对话。`
      : `「${proposal.title}」${memoryState[status]}。`));
    if (status !== "removed") note.append(button(status === "pending" ? "审核记忆" : "查看记忆",
      () => actions.review(status), "text-button"));
    answer.append(note);
  } else if (result.memory_job && result.memory_processing !== "succeeded") {
    const note = el("div", memoryProcessing[result.memory_processing] || memoryProcessing.queued, "notice");
    note.append(button("查看记忆任务", () => actions.memoryJob(result.memory_job), "text-button"));
    answer.append(note);
  } else if (result.memory_processing === "full") {
    answer.append(el("p", "任务队列已满，本轮未启动自动记忆提炼。", "muted"));
  }
  for (const gap of result.gaps || []) answer.append(el("p", gap, "gap"));
  if (result.mode === "triage" && result.claims?.length) answer.append(replyDraft());
  if (result.trace?.length) {
    const trace = el("details");
    trace.append(el("summary", "查看执行过程"), stageList(result.trace));
    answer.append(trace);
  }
  wrapper.append(el("p", question, "user-turn"), answer);
  return wrapper;
}

export function inspectorView(tab, turn, execution, summary, documents, actions) {
  const result = turn?.result;
  if (tab === "progress") {
    const records = execution?.events.length ? execution.events : (result?.trace || []);
    return records.length ? [stageList(records)] : [el("p", "发起问答后可查看规划、检索和引文核验进度。")];
  }
  if (tab === "memory") {
    const notes = result ? (result.memory_context || result.memory_notes || []) : [];
    const copies = notes.map(memory => sourceRow(memory.title, kinds[memory.kind], () => actions.review("active")));
    if (result?.memory_proposal) {
      const proposal = result.memory_proposal;
      const status = proposal.current_status || proposal.status;
      if (status !== "removed") copies.push(sourceRow(proposal.title, memoryState[status], () => actions.review(status)));
    }
    if (copies.length) return copies;
    return [el("p", `${summary.memories || 0} 条已确认 · ${summary.pending_memories || 0} 条待确认`),
      button("管理客户记忆", () => actions.review("active"))];
  }
  if (result) {
    const sources = result.claims.flatMap(claim => claim.sources);
    const unique = new Map(sources.map(source => [source.id, source]));
    if (!unique.size) return [el("p", "这轮没有引用知识库文档。")];
    return [...unique.values()].map(source => sourceRow(source.name, source.location, () => showSource(source)));
  }
  return [el("p", `当前知识库有 ${summary.documents || 0} 份资料、${summary.chunks || 0} 个可检索片段。`),
    ...documents.filter(doc => !doc.retired).slice(0, 4)
      .map(doc => sourceRow(doc.label || doc.name, `${doc.chunks} 个片段`, () => actions.document(doc.id))),
    button("打开知识库", actions.documents)];
}
