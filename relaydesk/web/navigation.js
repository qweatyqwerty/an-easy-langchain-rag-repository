export const views = {
  assistant: "客服助手", incidents: "工单看板", documents: "资料库", wiki: "主题 Wiki",
  "knowledge-graph": "知识图谱", search: "检索测试", memories: "工作区记忆", jobs: "任务中心", reports: "支持报告"
};

const keyed = new Set(["assistant", "incidents", "documents", "wiki", "knowledge-graph", "reports"]);
const incidentPanels = new Set(["evidence", "timeline", "publication"]);
const numeric = /^[1-9]\d{0,8}$/;
const identifier = /^[a-zA-Z0-9_-]{1,80}$/;

export function readRoute(hash) {
  if (!hash.startsWith("#/")) return null;
  const [workspace, view, key, panel, ...extra] = hash.slice(2).split("/");
  if (extra.length || !identifier.test(workspace) || !Object.hasOwn(views, view)) return null;
  if (key && (!identifier.test(key) || !keyed.has(view))) return null;
  if (view === "reports" && !key) return null;
  if (panel && (!key || !(view === "incidents" ? incidentPanels.has(panel)
    : (view === "reports" || view === "assistant") && numeric.test(panel)))) return null;
  return { workspace, view, key: key || null, panel: panel || null };
}

export function routeHash(workspace, view, key, panel) {
  return "#/" + [workspace, view, key, panel].filter(Boolean).map(encodeURIComponent).join("/");
}
