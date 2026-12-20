import { esc, short, words, badge, duration, empty, href, url, icon } from "./app.js";
export const pages = {
  runs: ["All runs", "runs"],
  attention: ["Needs attention", "alert"],
  prep: ["Preparations", "box"],
  images: ["Image checks", "verify"],
};
const time = (t) =>
  t
    ? new Date(t).toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
function table(rows, prep) {
  if (!rows.length) return empty("No matching records on this page.");
  const headers = prep
    ? ["Tool / attempt", "Stage", "Outcome", "Reason", "Elapsed", "Recorded"]
    : ["Task / run", "Repository", "Status", "Provider", "Elapsed", "Recorded"];
  return (
    '<div class="panel history"><table><thead><tr>' +
    headers.map((h) => "<th>" + h + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map((r) => {
        const title = prep
          ? esc(r.tool)
          : '<a href="' +
            href(r.id) +
            '">' +
            (r.id.startsWith("img-") ? words(r.task) : esc(r.task)) +
            "</a>";
        const info = prep
          ? short(r.project)
          : r.reason
            ? words(r.reason)
            : r.kind === "unknown"
              ? ""
              : words(r.kind);
        return (
          "<tr><td>" +
          title +
          "<small>" +
          short(r.id) +
          "</small></td><td>" +
          (prep ? words(r.stage) : icon("repo") + " " + esc(r.repo)) +
          "<small>" +
          (prep ? info : short(r.checkout)) +
          "</small></td><td>" +
          badge(r.status) +
          (r.waiting ? "<small>Waiting on agent</small>" : "") +
          (r.stale
            ? "<small>Stale reporting</small>"
            : r.missing
              ? "<small>No activity file</small>"
              : "") +
          "</td><td>" +
          (prep ? words(r.reason) : esc(r.provider) + "<small>" + info + "</small>") +
          "</td><td>" +
          duration(r.seconds) +
          "</td><td>" +
          time(r.time) +
          "</td></tr>"
        );
      })
      .join("") +
    "</tbody></table></div>"
  );
}
function select(k, name, options) {
  const current = url().get(k);
  if (current && !options.has(current)) options.set(current, current);
  return (
    '<select name="' +
    k +
    '" aria-label="' +
    name +
    '"><option value="">All ' +
    name +
    "</option>" +
    [...options]
      .map(
        ([v, s]) =>
          '<option value="' +
          esc(v) +
          '" ' +
          (current === v ? "selected" : "") +
          ">" +
          esc(s) +
          "</option>",
      )
      .join("") +
    "</select>"
  );
}
export function historyView(data, view) {
  const prep = view === "prep",
    issue = view === "attention",
    images = view === "images",
    items = [...data.active, ...data.runs];
  const suffix = data.total === 1 ? "" : "s";
  const q = url();
  q.set("before", data.more);
  return (
    '<div class="title"><h1>' +
    pages[view][0] +
    '</h1><span class="sub">' +
    data.total +
    " " +
    (prep
      ? "preparation attempt" + suffix
      : images
        ? "standalone check" + suffix
        : "run" + suffix + " in this home") +
    "</span></div>" +
    (data.gap ? empty("Some records unavailable or active page limit reached.") : "") +
    (images
      ? '<p class="sub">Standalone evidence · Never eligible for delivery</p>'
      : prep
        ? '<p class="sub">Operational outcomes · Separate from delivery runs</p>'
        : '<form id="filters"><input type="hidden" name="view" value="' +
          view +
          '">' +
          select(
            "repo",
            "repositories",
            new Map(
              items
                .filter((r) => r.checkout)
                .map((r) => [r.checkout, r.repo + " · " + r.checkout.slice(0, 6)]),
            ),
          ) +
          select("provider", "providers", new Map(items.map((r) => [r.provider, r.provider]))) +
          select(
            "status",
            "statuses",
            new Map(
              [
                "running",
                "queued",
                "waiting",
                "verifying",
                "passed",
                "failed",
                "blocked",
                "rejected",
                "interrupted",
              ].map((s) => [s, s]),
            ),
          ) +
          '<a href="?view=' +
          view +
          '">Reset</a></form>') +
    (issue
      ? '<p class="notice"><a href="?view=prep&amp;status=issues">' +
        data.preparations +
        " blocked or failed preparation" +
        (data.preparations === 1 ? "" : "s") +
        "</a> · Historical outcomes include earlier attempts.</p>"
      : "") +
    (data.active.length
      ? issue
        ? "<h2>Activity requiring attention</h2>" +
          table(
            data.active.filter((r) => r.waiting || r.stale || r.missing || r.status === "waiting"),
          )
        : '<h2>In progress <span class="count">' +
          data.active.length +
          "</span></h2>" +
          table(data.active)
      : "") +
    "<h2>" +
    (issue ? "Blocked and unsuccessful runs" : "History") +
    "</h2>" +
    table(data.runs, prep) +
    '<div class="pager">' +
    (url().has("before")
      ? '<a href="?' +
        esc(new URLSearchParams([...q].filter(([k]) => k !== "before"))) +
        '">Newest</a>'
      : "") +
    (data.more ? '<a href="?' + esc(q) + '">Older records →</a>' : "") +
    "</div>"
  );
}
