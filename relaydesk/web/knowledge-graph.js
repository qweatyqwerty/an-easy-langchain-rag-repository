import { forceView } from "./force-view.js";
import { request, workspace } from "./transport.js";
import { $, button, el, empty, field } from "./ui.js";
import { showSource } from "./conversation.js";

const NODE_WIDTH = 168;
const NODE_HEIGHT = 58;

// Each subtree owns a disjoint range of rows. Keep cross-links for rendering,
// but visit each node once even when a document links back to its topic.
function layout(graph, nodes) {
  const adjacent = new Map([...nodes.keys()].map(id => [id, new Set()]));
  for (const { from, to } of graph.edges) {
    adjacent.get(from).add(to);
    adjacent.get(to).add(from);
  }
  const pending = new Set(nodes.keys());
  let row = 0, columns = 0;
  while (pending.size) {
    const component = new Set([pending.values().next().value]);
    for (const id of component) {
      for (const next of adjacent.get(id)) component.add(next);
    }
    const ids = [...component];
    const roots = ids.filter(id => !graph.edges.some(edge => edge.from === id));
    const root = component.has(graph.center) ? graph.center
      : ids.length > 2 && roots.length === 1 ? roots[0]
      : ids.sort((a, b) => adjacent.get(b).size - adjacent.get(a).size)[0];
    const queue = [{ id: root, depth: 0, children: [] }];
    pending.delete(root);
    for (const parent of queue) {
      for (const id of adjacent.get(parent.id)) {
        if (!pending.delete(id)) continue;
        const child = { id, depth: parent.depth + 1, children: [] };
        parent.children.push(child);
        queue.push(child);
      }
    }
    function place({ id, depth, children }) {
      const rows = children.map(place);
      const y = rows.length ? (rows[0] + rows.at(-1)) / 2 : row++;
      columns = Math.max(columns, depth + 1);
      Object.assign(nodes.get(id), { x: 110 + depth * 286, y: 60 + y * 102 });
      return y;
    }
    place(queue[0]);
    row += .15;
  }
  return { width: 220 + (columns - 1) * 286, height: Math.ceil(120 + (row - 1.15) * 102) };
}

function edgeLine(a, b, offset) {
  const dx = b.x - a.x, dy = b.y - a.y;
  const length = Math.hypot(dx, dy) || 1;
  const ux = dx / length, uy = dy / length;
  const inset = Math.min((NODE_WIDTH / 2 + 4) / Math.abs(ux), (NODE_HEIGHT / 2 + 4) / Math.abs(uy), length * .44);
  return { x1: a.x + ux * inset - uy * offset, y1: a.y + uy * inset + ux * offset,
    x2: b.x - ux * inset - uy * offset, y2: b.y - uy * inset + ux * offset, ux, uy };
}

function canvasView(graph, nodes, viewport, onNode, onEdge) {
  const { width, height } = layout(graph, nodes);
  const world = el("div", undefined, "kg-world");
  world.style.width = width + "px";
  world.style.height = height + "px";
  const canvas = el("canvas");
  canvas.setAttribute("aria-hidden", "true");
  const ratio = Math.min(devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  world.append(canvas);
  const pairings = new Map();
  const pairs = graph.edges.map(edge => {
    const pair = [edge.from, edge.to].sort().join(":");
    const indices = pairings.get(pair) || [];
    pairings.set(pair, indices);
    indices.push(edge);
    return indices;
  });
  const labels = [...nodes.values()].map(n => ({ ...n, width: NODE_WIDTH, height: NODE_HEIGHT }));
  const lines = graph.edges.map((edge, index) => {
    const group = pairs[index];
    const offset = (group.indexOf(edge) - (group.length - 1) / 2) * 18 * (edge.from < edge.to ? 1 : -1);
    const line = edgeLine(nodes.get(edge.from), nodes.get(edge.to), offset);
    const control = button(edge.relation, () => onEdge(edge), "kg-edge");
    const positions = [.5, .31, .69, .22, .78].map(progress => ({
      x: line.x1 + (line.x2 - line.x1) * progress,
      y: line.y1 + (line.y2 - line.y1) * progress,
      width: edge.relation.length * 12 + 20, height: 24
    }));
    const label = positions.find(point => labels.every(other =>
      Math.abs(point.y - other.y) > (point.height + other.height) / 2 + 3 || Math.abs(point.x - other.x) > (point.width + other.width) / 2
    ));
    if (!label) control.dataset.crowded = "true";
    const anchor = label || positions[0];
    if (label) labels.push(label);
    control.style.left = anchor.x + "px";
    control.style.top = anchor.y + "px";
    control.setAttribute("aria-label", `${nodes.get(edge.from).title} → ${edge.relation} → ${nodes.get(edge.to).title}`);
    world.append(control);
    return { ...line, edge, control };
  });
  for (const node of nodes.values()) {
    const control = button(node.title, () => onNode(node), `kg-node kg-node--${node.wiki ? "wiki" : node.kind}`);
    const code = /^[A-Z][A-Z0-9]*[-_]\d+$/.test(node.title);
    const type = node.kind === "document" ? "来源文档" : node.wiki ? "Wiki 主题" : code ? "错误码" : "业务主题";
    if (code && !node.wiki) control.classList.add("kg-code");
    control.replaceChildren(el("small", type), el("span", node.title));
    control.title = node.title;
    control.style.left = node.x + "px";
    control.style.top = node.y + "px";
    node.control = control;
    world.append(control);
  }
  viewport.append(world);
  let zoom = 1, x = 0, y = 0, pointer = null;

  function position() {
    world.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
  }

  function fit() {
    zoom = Math.min(1.2, viewport.clientWidth / width, viewport.clientHeight / height);
    x = (viewport.clientWidth - width * zoom) / 2;
    y = (viewport.clientHeight - height * zoom) / 2;
    position();
  }

  function scale(factor) {
    const before = zoom;
    zoom = Math.max(.24, Math.min(2, zoom * factor));
    const cx = viewport.clientWidth / 2, cy = viewport.clientHeight / 2;
    x = cx - (cx - x) * zoom / before;
    y = cy - (cy - y) * zoom / before;
    position();
  }

  viewport.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.target.closest("button")) return;
    pointer = { id: event.pointerId, x: event.clientX, y: event.clientY, startX: x, startY: y };
    viewport.setPointerCapture(event.pointerId);
  });
  viewport.addEventListener("pointermove", event => {
    if (event.pointerId !== pointer?.id) return;
    x = pointer.startX + event.clientX - pointer.x;
    y = pointer.startY + event.clientY - pointer.y;
    position();
  });
  viewport.addEventListener("pointercancel", () => { pointer = null; });
  viewport.addEventListener("pointerup", event => {
    if (event.pointerId !== pointer?.id) return;
    const start = pointer;
    pointer = null;
    if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > 5) return;
    const rect = viewport.getBoundingClientRect();
    const ax = (event.clientX - rect.left - x) / zoom, ay = (event.clientY - rect.top - y) / zoom;
    let closest, distance = 10 / zoom;
    for (const line of lines) {
      const along = (ax - line.x1) * line.ux + (ay - line.y1) * line.uy;
      const span = Math.hypot(line.x2 - line.x1, line.y2 - line.y1);
      const perpendicular = Math.abs((ax - line.x1) * line.uy - (ay - line.y1) * line.ux);
      if (along >= 0 && along <= span && perpendicular < distance) {
        closest = line.edge;
        distance = perpendicular;
      }
    }
    if (closest) onEdge(closest);
  });
  viewport.addEventListener("keydown", event => {
    if (event.target !== viewport) return;
    const directions = { ArrowLeft: [35, 0], ArrowRight: [-35, 0], ArrowUp: [0, 35], ArrowDown: [0, -35] };
    if (!Object.hasOwn(directions, event.key)) return;
    event.preventDefault();
    const [dx, dy] = directions[event.key];
    x += dx; y += dy;
    position();
  });
  const resize = new ResizeObserver(() => { if (viewport.clientWidth) fit(); });
  resize.observe(viewport);
  fit();

  function highlight(node, selected) {
    ctx.clearRect(0, 0, width, height);
    for (const item of nodes.values()) {
      const nearby = selected ? [selected.from, selected.to].includes(item.id)
        : !node || item === node || graph.edges.some(e =>
          (e.from === node.id && e.to === item.id) || (e.to === node.id && e.from === item.id));
      item.control.classList.toggle("kg-muted", !nearby);
      item.control.setAttribute("aria-pressed", String(item === node));
    }
    for (const line of lines) {
      const { edge, x1, x2, y1, y2, ux, uy, control } = line;
      const related = node && (node.id === edge.from || node.id === edge.to);
      const active = edge === selected;
      control.hidden = !!control.dataset.crowded || lines.length > 15 && !related && !active;
      control.classList.toggle("active", active);
      const color = active ? "#1747a8" : edge.kind === "wiki" ? "#18776b" : "#71859b";
      ctx.strokeStyle = ctx.fillStyle = color;
      ctx.lineWidth = active ? 2.7 : related ? 1.7 : 1.15;
      ctx.globalAlpha = active || related || (!node && !selected) ? 1 : .22;
      ctx.setLineDash(edge.kind === "wiki" ? [4, 4] : []);
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(x2, y2);
      ctx.lineTo(x2 - ux * 8 - uy * 4, y2 - uy * 8 + ux * 4);
      ctx.lineTo(x2 - ux * 8 + uy * 4, y2 - uy * 8 - ux * 4);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  return { fit, scale, highlight, close: () => resize.disconnect() };
}

export function mountKnowledgeGraph({ scope, active, navigate, wiki, documentPage, run }) {
  let globalView = true;
  let serial = 0, cleanup, kind = "all", hops = "2";

  function close() {
    ++serial;
    cleanup?.();
    cleanup = null;
    $("knowledge-graph-page").replaceChildren();
  }

  function clear() {
    kind = "all";
    hops = "2";
    close();
  }

  async function open(center) {
    close();
    const requestId = serial, id = scope(), host = $("knowledge-graph-page");
    const current = () => requestId === serial && id === scope() && active(center);
    const heading = el("header", undefined, "page-head");
    const title = el("div");
    title.append(el("h1", "知识图谱"), el("p", "从主题、模块或错误码出发，查看关系与原文出处。"));
    heading.append(title);
    host.append(heading, empty("正在加载图谱…"));
    const useForce = !center && globalView;
    const params = new URLSearchParams({ kind, hops, global_view: useForce });
    if (center) params.set("center", center);
    let graph;
    try {
      graph = await request(workspace(id, `/wiki-graph?${params}`));
    } catch (error) {
      if (current()) host.replaceChildren(heading, empty(error.message), center
        ? button("返回概览", run(() => navigate()))
        : button("重新加载", run(() => open(null))));
      return;
    }
    if (!current()) return;
    const nodes = new Map(graph.nodes.map(node => [node.id, node]));
    const toolbar = el("div", undefined, "kg-toolbar");
    const form = el("form", undefined, "kg-search");
    const query = el("input");
    Object.assign(query, { type: "search", placeholder: "搜索主题或错误码", maxLength: 100, required: true });
    query.setAttribute("aria-label", "搜索图谱主题");
    const submit = el("button", "定位", "primary");
    form.append(query, submit);
    const matches = el("div", undefined, "kg-matches");
    matches.setAttribute("aria-live", "polite");
    let search = 0;
    form.addEventListener("submit", run(async event => {
      event.preventDefault();
      const version = ++search, text = query.value.trim();
      if (!text) return;
      const local = [...nodes.values()].filter(n => n.title.toLowerCase().includes(text.toLowerCase()));
      if (local.length) {
        matches.replaceChildren(...local.slice(0,12).map(n => button(n.title, () => showNode(n))));
        showNode(local[0]);
        return;
      }
      const params = new URLSearchParams({ q: text, limit: 10 });
      const { topics } = await request(workspace(id, `/wiki?${params}`));
      if (!current() || version !== search) return;
      if (topics.length === 1) return navigate(topics[0].id);
      matches.replaceChildren(...topics.map(topic => button(topic.title, run(() => navigate(topic.id)))));
      if (!topics.length) matches.append(empty("没有匹配的主题。"));
    }));
    const filter = el("select");
    for (const [value, label] of Object.entries({ all: "全部关系", support: "业务关系", wiki: "Wiki 来源" })) {
      const option = el("option", label);
      option.value = value;
      filter.append(option);
    }
    filter.value = kind;
    filter.addEventListener("change", run(() => { kind = filter.value; return open(center); }));
    const depth = el("select");
    for (const value of ["1", "2", "3"]) {
      const option = el("option", `${value} 跳`);
      option.value = value;
      depth.append(option);
    }
    depth.value = hops;
    depth.disabled = !center;
    depth.addEventListener("change", run(() => { hops = depth.value; return open(center); }));
    toolbar.append(form, field("类型", filter), field("范围", depth));
    if (!center) {
      const toggle = el("div", undefined, "kg-switch");
      for (const [value, name] of [[true, "全局网络"], [false, "分层视图"]]) {
        const choice = button(name, run(() => { globalView = value; return open(null); }));
        choice.setAttribute("aria-pressed", String(globalView === value));
        toggle.append(choice);
      }
      toolbar.prepend(toggle);
    }
    if (center) toolbar.append(button("返回概览", run(() => navigate())));
    const stage = el("section", undefined, "panel kg-stage");
    stage.append(toolbar, matches);
    const viewport = el("div", undefined, "kg-viewport");
    viewport.tabIndex = 0;
    viewport.setAttribute("aria-label", "知识图谱画布");
    const info = el("aside", undefined, "panel kg-detail");
    info.setAttribute("aria-label", "图谱详情");
    const grid = el("div", undefined, "kg-grid");
    grid.append(stage, info);
    host.replaceChildren(heading, grid);
    if (!nodes.size) {
      stage.append(empty(kind === "wiki" ? "当前知识库没有 Wiki 来源。可到主题 Wiki 编译已有资料。" : "当前知识库没有可用关系。"));
      info.append(button("打开主题 Wiki", run(() => wiki())));
      return;
    }
    const controls = el("div", undefined, "kg-controls");
    const legend = el("p", `${nodes.size} 个节点 · ${graph.edges.length} 条连线${graph.truncated ? " · 已限制范围，可定位主题查看附近关系" : ""}`);
    legend.className = "muted";
    const footer = el("div", undefined, "kg-footer");
    footer.append(legend, el("p", "实线：业务关系 · 虚线：Wiki 引用 · 拖动空白处平移", "muted"));
    if (useForce) {
      const key = el("div", undefined, "kg-key");
      for (const [title,color] of [["业务","#356cdc"],["实体","#e76448"],["主题","#8253cb"],["文档","#0e9c82"],["错误码","#e39a21"]]) {
        const label = el("span", title);
        label.style.setProperty("--dot",color);
        key.append(label);
      }
      controls.prepend(key);
    }
    stage.append(controls, viewport, footer);
    const diagram = (useForce ? forceView : canvasView)(graph, nodes, viewport, showNode, showEdge);
    cleanup = diagram.close;
    controls.append(button("＋", () => diagram.scale(1.25)), button("−", () => diagram.scale(.8)),
      button("适应画布", diagram.fit));
    controls.children[useForce ? 1 : 0].setAttribute("aria-label", "放大图谱");
    controls.children[useForce ? 2 : 1].setAttribute("aria-label", "缩小图谱");
    if (center) showNode(nodes.get(center));
    else {
      info.append(el("h2", "关联最多的节点"), el("p", "点击节点查看邻居，点击连线核对原文。", "muted"));
      const ranked = [...nodes.values()].map(n => [n, graph.edges.filter(e => e.from===n.id || e.to===n.id).length]);
      for (const [n,count] of ranked.sort((a,b) => b[1]-a[1]).slice(0,8)) {
        info.append(button(n.title + " · " + count, () => showNode(n), "source-row"));
      }
    }

    function description(edge) {
      return `${nodes.get(edge.from).title} → ${edge.relation} → ${nodes.get(edge.to).title}`;
    }

    function showNode(node) {
      diagram.highlight(node, null);
      const neighbors = graph.edges.filter(edge => edge.from === node.id || edge.to === node.id);
      const actions = el("div", undefined, "button-row");
      if (center !== node.id) actions.append(button("查看附近关系", run(() => navigate(node.id))));
      const target = node.kind === "document" ? ["打开资料", () => documentPage(node.document_id)]
        : ["打开主题 Wiki", () => wiki(node.id)];
      if (node.kind !== "entity" || node.wiki) actions.append(button(target[0], run(target[1]), "quiet"));
      info.replaceChildren(el("p", node.kind === "document" ? "来源文档" : node.wiki ? "Wiki 主题" : node.kind === "entity" ? "模型实体" : "业务主题", "kg-type"),
        el("h2", node.title), actions);
      if (neighbors.length) {
        const group = el("div", undefined, "kg-neighbors");
        for (const edge of neighbors) group.append(button(description(edge), () => showEdge(edge), "source-row"));
        info.append(group);
      } else info.append(empty("当前筛选下没有连线。"));
    }

    function showEdge(edge) {
      diagram.highlight(null, edge);
      const actions = el("div", undefined, "button-row");
      for (const key of [edge.from, edge.to]) {
        const node = nodes.get(key);
        actions.append(button(node.title, () => showNode(node), "quiet"));
      }
      info.replaceChildren(el("p", edge.inferred ? "模型提取 · 请核对原文" : edge.kind === "wiki" ? "Wiki 引用" : "业务关系", "kg-type"),
        el("h2", description(edge)), actions);
      for (const source of edge.sources) {
        const section = el("section", undefined, "kg-proof");
        section.append(el("p", source.quote), button(`${source.name} · ${source.location}`, run(async () => {
          const data = await request(workspace(id, `/documents/${encodeURIComponent(source.document_id)}`));
          if (!current()) return;
          if (data.retired) throw new Error("这份资料已停用，请刷新图谱。");
          const chunk = data.chunks.find(chunk => chunk.id === source.id);
          if (!chunk) throw new Error("找不到此原文片段。");
          showSource({ ...source, text: chunk.text });
        }), "citation"));
        info.append(section);
      }
    }
    if (!center) diagram.highlight(null, null);
  }

  return { open, clear, close };
}
