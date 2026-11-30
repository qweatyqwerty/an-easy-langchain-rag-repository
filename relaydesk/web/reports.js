import { $, button, dialogForm, el, field, formatDate, notify, pill, showDialog, stageLine } from "./ui.js";
import { request, watchJob, workspace } from "./transport.js";

export async function openReport(incidentId, id, version, { isCurrent, navigate, back, setWatch, run }) {
  const path = workspace(id, `/incidents/${incidentId}/reports`);
  let history = [];
  let before = null;
  let selectedSection;
  let serial = 0;

  async function load() {
    const token = ++serial;
    const data = await request(version ? `${path}/${version}` : path);
    if (!isCurrent() || token !== serial) return;
    history = data.history;
    if (data.report && !history.some(item => item.version === data.report.version)) history.push(data.report);
    before = data.before;
    render(data);
  }

  function start(data, key, control) {
    return run(async () => {
      control.disabled = true;
      try {
        await request(`${path}/runs`, {
          method: "POST", key: crypto.randomUUID(),
          body: { case_revision: data.case_revision, version: data.latest_version, section: key }
        });
        await load();
      } finally {
        control.disabled = false;
      }
    })();
  }

  function edit(data, item) {
    const text = el("textarea");
    text.name = "body";
    text.value = item.body;
    text.rows = 12;
    text.maxLength = 12000;
    text.required = true;
    const form = dialogForm([field(item.title, text)], "保存新版本", async values => {
      await request(`${path}/sections/${item.key}`, {
        method: "PATCH",
        body: { case_revision: data.case_revision, version: data.latest_version, body: values.get("body") }
      });
      await load();
    });
    showDialog("编辑报告章节", data.incident_code, form);
  }

  function render(data) {
    const { report } = data;
    const head = report?.version === data.latest_version;
    const body = el("div", undefined, "report-view");
    const header = el("header", undefined, "page-head reading-head");
    const title = el("div");
    title.append(el("h1", "支持报告"), el("p", [data.incident_code, report?.case_title].filter(Boolean).join(" · ")));
    const controls = el("div", undefined, "button-row");
    if (!report || head) {
      const label = report ? "增量更新" : "生成支持报告";
      const build = button(label, () => start(data, null, build), "primary");
      build.disabled = Boolean(data.active_job);
      controls.append(build);
    }
    if (report) {
      const link = el("a", "下载 Word", "secondary");
      link.href = `${path}/${report.version}/word`;
      link.download = "";
      controls.append(link);
    }
    header.append(title, controls);
    let stop = null;
    const progress = el("div", undefined, "notice");
    progress.setAttribute("role", "status");
    if (data.active_job) {
      progress.textContent = "报告任务已进入队列。";
      body.append(progress);
      stop = watchJob(id, data.active_job, {
        stage: event => { progress.textContent = stageLine(event); },
        done: job => {
          if (!body.isConnected || !isCurrent()) return;
          if (job.status === "succeeded") {
            notify(job.result?.changed?.length ? "报告新版本已保存。" : "本次没有需要更新的自动章节。");
          } else {
            notify(job.error || "报告任务已取消。", true);
          }
          run(load)();
        },
        error: error => { if (body.isConnected) progress.textContent = error.message; }
      });
    }
    if (!report) {
      if (!data.active_job) body.append(el("p", "汇总工单信息、排查记录、已链接的助手证据和下一步。", "muted"));
    } else {
      body.append(el("p", `报告 V${report.version} · 工单修订 ${report.case_revision} · ${formatDate(report.created_at)}`, "muted"));
      const versionPanel = el("details", undefined, "panel report-history");
      versionPanel.append(el("summary", "历史版本与对比"));
      const versionRows = el("div", undefined, "button-row");
      const versions = el("select");
      const compareFrom = el("select");
      const diff = el("div");
      const refreshOptions = () => {
        versions.replaceChildren();
        compareFrom.replaceChildren();
        for (const version of history) {
          const label = `V${version.version} · ${version.origin === "manual" ? "人工编辑" : "生成"}`;
          const option = el("option", label);
          option.value = version.version;
          versions.append(option);
          if (version.version !== report.version) compareFrom.append(option.cloneNode(true));
        }
        versions.value = report.version;
        compareFrom.disabled = !compareFrom.options.length;
      };
      refreshOptions();
      versions.addEventListener("change", run(() => navigate(Number(versions.value) === data.latest_version
        ? null : versions.value)));
      versionRows.append(field("查看历史版本", versions));
      if (data.latest_version > 1) {
        versionRows.append(field("对比版本", compareFrom), button("对比", run(async () => {
          if (!compareFrom.value) return;
          const params = new URLSearchParams({ before: compareFrom.value, after: report.version });
          const result = await request(`${path}/compare?${params}`);
          if (!body.isConnected || !isCurrent()) return;
          diff.replaceChildren(el("h3", `V${result.before} → V${result.after}`));
          if (!result.changes.length) diff.append(el("p", "章节没有差异。"));
          for (const item of result.changes) {
            diff.append(el("h4", item.title));
            if (item.source_changed) diff.append(pill("输入已更新", "blue"));
            if (item.before_origin !== item.after_origin) {
              diff.append(pill(item.after_origin === "manual" ? "改为人工编辑" : "改为自动生成"));
            }
            if (item.diff) diff.append(el("pre", item.diff, "report-diff"));
          }
        })));
      }
      if (before) {
        const loadOlder = button("更早版本", run(async () => {
          loadOlder.disabled = true;
          try {
            const older = await request(`${path}?before=${before}`);
            if (!body.isConnected || !isCurrent()) return;
            history.push(...older.history.filter(item => !history.some(known => known.version === item.version)));
            before = older.before;
            refreshOptions();
          } finally {
            loadOlder.disabled = !before;
          }
        }));
        versionRows.append(loadOlder);
      }
      versionPanel.append(versionRows, diff);
      const chapters = el("nav", undefined, "segment section-nav");
      chapters.setAttribute("aria-label", "报告章节");
      const sections = el("div", undefined, "panel report-chapters");
      const entries = [];
      if (!report.sections.some(item => item.key === selectedSection)) selectedSection = report.sections[0]?.key;
      function pick(key) {
        selectedSection = key;
        for (const entry of entries) {
          entry.control.setAttribute("aria-pressed", String(entry.key === key));
          entry.part.hidden = entry.key !== key;
        }
      }
      for (const item of report.sections) {
        const part = el("section", undefined, "report-section");
        const title = el("h3", item.title);
        if (item.origin === "manual") title.append(pill("人工编辑", "blue"));
        if (head && data.stale.includes(item.key)) title.append(pill("输入已更新", "warning"));
        part.append(title, el("p", item.body, "report-text"));
        if (head) {
          const actions = el("div", undefined, "button-row");
          const regenerate = button("重新生成本节", () => start(data, item.key, regenerate), "quiet");
          regenerate.disabled = Boolean(data.active_job);
          actions.append(button("编辑本节", () => edit(data, item), "secondary"), regenerate);
          part.append(actions);
        }
        const control = button(item.title, () => pick(item.key));
        entries.push({ key: item.key, control, part });
        chapters.append(control);
        sections.append(part);
      }
      pick(selectedSection);
      body.append(chapters, sections, versionPanel);
    }
    $("report-page").replaceChildren(button("← 返回工单", back, "quiet"), header, body);
    setWatch(stop);
  }

  await load();
}
