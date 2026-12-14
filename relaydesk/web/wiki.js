import { $, button, el, empty, field } from "./ui.js";
import { request, workspace } from "./transport.js";
import { showSource } from "./conversation.js";

export function relationshipTitle(link) {
  return `${link.from.title} → ${link.relation} → ${link.to.title}`;
}

export function graphResults(data, host) {
  host.replaceChildren();
  if (data.seeds.length) host.append(el("p", `起点 · ${data.seeds.join("、")}`, "muted"));
  if (!data.paths.length) {
    host.append(empty(data.seeds.length ? "当前资料没有完整路径。" : "没有命中主题。试试 Wiki 中的告警或值班组名称。"));
  }
  for (const [index, path] of data.paths.entries()) {
    const group = el("section", undefined, "wiki-path");
    group.append(el("h3", `路径 ${index + 1} · ${path.length} 跳`));
    for (const link of path) {
      group.append(button(relationshipTitle(link), () => showSource(link.source), "citation"));
    }
    host.append(group);
  }
  if (data.truncated) host.append(el("p", "已达路径展示上限。", "muted"));
}

export function mountWiki({ scope, active, navigate, openJobs, openGraph, run }) {
  let serial = 0;
  let query = "";

  function clear() {
    serial++;
    query = "";
    $("wiki-page").replaceChildren();
  }

  function header(title, description) {
    const element = el("header", undefined, "page-head reading-head");
    const copy = el("div");
    copy.append(el("h1", title), el("p", description));
    element.append(copy);
    return element;
  }

  async function list(offset = 0) {
    const id = scope();
    const requestId = ++serial;
    const path = workspace(id, "/wiki");
    const [result, settings] = await Promise.all([
      request(`${path}?${new URLSearchParams({ q: query, offset })}`),
      request(`${path}/settings`),
    ]);
    if (requestId !== serial || id !== scope() || !active(null)) return;
    const body = el("div", undefined, "wiki-content");
    const form = el("form", undefined, "wiki-filter");
    const input = el("input");
    Object.assign(input, { type: "search", value: query, maxLength: 100 });
    const submit = el("button", "搜索", "secondary");
    submit.type = "submit";
    form.append(field("搜索 Wiki 主题", input), submit);
    form.addEventListener("submit", run(event => {
      event.preventDefault();
      query = input.value.trim();
      return list();
    }));
    body.append(form, el("p", `${result.total} 个主题`, "muted"));
    const topics = el("div", undefined, "wiki-topics");
    for (const item of result.topics) {
      const card = button("", run(() => navigate(item.id)), "source-row wiki-topic");
      card.append(el("strong", item.title), el("small", [
        item.compiled ? "有模型摘录" : "", item.relations ? `${item.relations} 条关系` : ""
      ].filter(Boolean).join(" · ")));
      topics.append(card);
    }
    body.append(topics);
    if (!result.topics.length) body.append(empty("没有匹配的主题。Wiki 会在资料入库后从已识别的关系整理主题。"));
    if (offset) body.append(button("上一页", run(() => list(Math.max(0, offset - 24))), "secondary"));
    if (result.more) body.append(button("下一页", run(() => list(offset + 24)), "secondary"));
    const heading = header("主题 Wiki", "按主题浏览资料中的关系、相关条目和原文出处。");
    const actions = el("div", undefined, "button-row");
    actions.append(button("打开知识图谱", run(() => openGraph())));
    heading.append(actions);
    if (settings.enabled) {
      if (settings.job) {
        actions.append(button("查看编译任务", run(openJobs), "secondary"));
      } else {
        const start = button("用模型更新", run(async () => {
          start.disabled = true;
          try {
            await request(workspace(id, "/jobs/wiki"), { method: "POST" });
            if (id === scope() && active(null)) await openJobs();
          } finally { start.disabled = false; }
        }), "primary");
        actions.append(start);
      }
      const automatic = el("input");
      automatic.type = "checkbox";
      automatic.checked = settings.automatic;
      automatic.addEventListener("change", run(async () => {
        automatic.disabled = true;
        try {
          await request(`${path}/settings`, { method: "PUT", body: { automatic: automatic.checked } });
          if (id === scope() && active(null)) await list(offset);
        } catch (error) {
          automatic.checked = settings.automatic;
          throw error;
        } finally { automatic.disabled = false; }
      }));
      actions.append(field("新增资料自动更新", automatic));
      body.prepend(el("p", `${settings.pages} 个已编译主题 · ${settings.remaining_sources} 个片段待提炼 · ${settings.remaining_pages} 个主题待整理。更新时会把相关资料发送到配置的聊天模型。`, "muted"));
    }
    $("wiki-page").replaceChildren(heading, body);
  }

  async function topic(key, offset = 0) {
    const id = scope();
    const requestId = ++serial;
    const path = workspace(id, "/wiki");
    const page = await request(`${path}/${key}?offset=${offset}`);
    if (requestId !== serial || id !== scope() || !active(key)) return;
    const body = el("div", undefined, "wiki-content");
    const back = button("← 返回主题列表", run(() => navigate()), "quiet");
    const markdown = el("a", "下载 Markdown", "secondary");
    markdown.href = `${path}/${key}/markdown`;
    markdown.download = "";
    const heading = header(page.title, `${page.documents} 份生效资料${page.total ? ` · ${page.total} 条来源关系` : ""}`);
    const actions = el("div", undefined, "button-row");
    actions.append(button("在图谱中查看", run(() => openGraph(key))), markdown);
    heading.append(actions);
    if (page.compiled && offset === 0) {
      const { method, revision, points, related } = page.compiled;
      const article = el("section", undefined, "panel wiki-relation wiki-compiled");
      const title = method === "model" ? "模型整理" : method === "pending" ? "已核验摘录 · 待整理" : "已核验摘录";
      article.append(el("h2", revision ? `${title} · V${revision}` : title));
      for (const point of points) {
        const item = el("section");
        item.append(el("p", point.text));
        for (const source of point.sources) {
          item.append(button(`${source.name} · ${source.location}`, () => showSource(source), "citation"));
        }
        article.append(item);
      }
      if (related.length) {
        const links = el("div", undefined, "button-row");
        links.append(el("span", "同源主题", "muted"));
        for (const neighbor of related) links.append(button(neighbor.title, run(() => navigate(neighbor.id)), "quiet"));
        article.append(links);
      }
      body.append(article);
    }
    for (const [relation, values] of Object.entries(page.alternatives)) {
      body.append(el("p", `${relation}存在不同记录 · ${values.join("、")}，请核对各自适用条件。`, "notice"));
    }
    for (const link of page.relations) {
      const neighbor = link.from.id === key ? link.to : link.from;
      const row = el("section", undefined, "panel wiki-path wiki-relation");
      row.append(el("h3", relationshipTitle(link)), el("p", link.source.quote),
        button("打开关联主题", run(() => navigate(neighbor.id)), "secondary"),
        button("查看原文", () => showSource(link.source), "quiet"));
      body.append(row);
    }
    if (offset) body.append(button("上一页", run(() => topic(key, Math.max(0, offset - 24))), "secondary"));
    if (offset + page.relations.length < page.total) body.append(button("下一页", run(() => topic(key, offset + 24)), "secondary"));
    $("wiki-page").replaceChildren(back, heading, body);
  }

  return {
    clear,
    open(key) {
      $("wiki-page").replaceChildren(el("p", "正在加载主题…", "muted"));
      return key ? topic(key) : list();
    }
  };
}
