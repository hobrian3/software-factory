import { esc, short, words, badge, duration, empty } from "./app.js";
const clock = (t) => (t ? new Date(t).toISOString().slice(11, 19) : "—");
function row(e) {
  const title =
    (e.type === "factory" ? "Factory" : e.type === "test" ? "Agent-reported test" : words(e.type)) +
    (e.type === e.action ? "" : " · " + words(e.action));
  return (
    '<details data-key="' +
    e.id +
    '" class="event"><summary><code>' +
    clock(e.time) +
    "</code><b>" +
    title +
    "</b>" +
    short(e.owner || e.invocation) +
    badge(e.status) +
    '</summary><p class="proof">' +
    esc(e.time) +
    " · Attempt " +
    esc(e.attempt) +
    " · Invocation " +
    short(e.invocation) +
    (e.call ? " · Call " + short(e.call) : "") +
    " · " +
    clock(e.start) +
    " – " +
    clock(e.finish) +
    " · " +
    duration(e.duration) +
    (e.retry != null ? " · Retry " + e.retry : "") +
    (e.approval ? " · Approval " + esc(e.approval) : "") +
    (e.depends ? " · Dependency " + short(e.depends) : "") +
    "</p></details>"
  );
}
export function timeline(r) {
  const types = [...new Set(r.events.map((e) => e.type))];
  return (
    '<h2>Execution timeline</h2><div class="attempts"><label>Activity <select id="filter">' +
    ["all", ...types].map((t) => "<option>" + t + "</option>").join("") +
    '</select></label>All attempts · UTC</div><div class="panel feed">' +
    (r.events.map((e) => '<div data-type="' + e.type + '">' + row(e) + "</div>").join("") ||
      empty("Activity unavailable")) +
    "</div>"
  );
}
export function agents(r) {
  const calls = new Map(r.boundaries.map((b) => [b.invocation, b]));
  for (const e of r.events)
    if (e.invocation && !calls.has(e.invocation) && e.action !== "review_check")
      calls.set(e.invocation, {
        role:
          e.action === "generating"
            ? "Implementation"
            : e.action === "reviewing"
              ? "Reviewer"
              : "Reported activity",
        attempt: e.attempt,
        status: e.status,
        provider: e.action === "reviewing" ? "Unknown" : r.provider,
      });
  return (
    '<div class="title"><h2>Agent hierarchy</h2><button id="layout" aria-pressed="false">List view</button></div><p class="sub">All attempts · Latest reported activity in UTC</p>' +
    ([...calls]
      .map(([id, b]) => {
        const events = r.events.filter((e) => e.invocation === id && e.owner);
        const nodes = new Map(events.filter((e) => e.type === "agent").map((e) => [e.owner, e]));
        const shown = new Set();
        function tree(a, depth = 0) {
          if (shown.has(a.owner) || depth > 12) return "";
          shown.add(a.owner);
          const own = events.filter((e) => e.owner === a.owner),
            latest = own.at(-1);
          const children = [...nodes.values()]
            .filter((c) => c.parent === a.owner)
            .map((c) => tree(c, depth + 1))
            .join("");
          return (
            '<li><details open data-key="' +
            a.owner +
            '"><summary>' +
            words(a.action) +
            " " +
            short(a.owner) +
            " " +
            badge(a.status) +
            '</summary><div class="sub">' +
            (a.parent && !nodes.has(a.parent) ? "Parent unavailable · " : "") +
            words(latest.action) +
            " · " +
            clock(latest.time) +
            " · " +
            duration(a.duration) +
            (a.depends ? " · Waiting on " + short(a.depends) : "") +
            "</div>" +
            own
              .filter((e) => e.type !== "agent")
              .map(row)
              .join("") +
            (children ? "<ul>" + children + "</ul>" : "") +
            "</details></li>"
          );
        }
        const roots = [...nodes.values()]
          .filter((a) => !a.parent || !nodes.has(a.parent))
          .map((a) => tree(a))
          .join("");
        return (
          '<section class="panel graph"><div class="line"><b>' +
          esc(b.role) +
          " · " +
          esc(b.provider) +
          "</b>" +
          short(id) +
          "Attempt " +
          esc(b.attempt) +
          badge(b.status) +
          duration(b.duration) +
          " · " +
          clock(b.start) +
          " – " +
          clock(b.finish) +
          "</div><ul>" +
          roots +
          "</ul>" +
          (![...nodes.values()].some((n) => n.parent) ? "Subagent activity unavailable. " : "") +
          (!events.some((e) => e.type === "tool") ? "Tool activity unavailable. " : "") +
          events
            .filter((e) => !shown.has(e.owner))
            .map(row)
            .join("") +
          "</section>"
        );
      })
      .join("") || empty("Subagent activity unavailable. Tool activity unavailable."))
  );
}
