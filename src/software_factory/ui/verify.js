import { esc, short, words, badge, empty, duration } from "./app.js";
const stage = (i) => (i === 0 ? "Baseline" : i === 1 ? "Initial" : "Repair " + (i - 1));
export function verification(r) {
  const { stages, replays } = r.verification,
    cur = stages[r.selected];
  const rows = cur.requirements.map(
    (q, i) =>
      "<tr><td><b>" +
      esc(q.id) +
      "</b> " +
      esc(q.title || "No retained summary") +
      "</td><td><code>" +
      esc(q.check || "Unmapped") +
      "</code></td>" +
      stages.map((s) => "<td>" + badge(s.requirements[i].status) + "</td>").join("") +
      "</tr>",
  );
  return (
    r.events
      .filter((e) => e.type === "test" && e.attempt === r.selected)
      .map(
        (e) =>
          '<p class="notice">Agent-reported test · ' +
          short(e.owner) +
          badge(e.status) +
          " No acceptance authority</p>",
      )
      .join("") +
    (rows.length
      ? '<h2>Requirement coverage</h2><div class="panel scroll" role="region" aria-label="Requirement comparison" tabindex="0"><table><thead><tr><th>Requirement</th><th>Explicit check</th>' +
        stages.map((s) => "<th>" + stage(s.attempt) + "</th>").join("") +
        "</tr></thead><tbody>" +
        rows.join("") +
        "</tbody></table></div>"
      : empty("No explicit requirement mapping recorded.")) +
    '<h2>Check evidence</h2><p class="sub">Changes compare consecutive stages. Expand a check for evidence and test details.</p>' +
    stages
      .map(
        (s) =>
          '<details data-key="stage' +
          s.attempt +
          '" class="stage panel" ' +
          (s.attempt === r.selected || s.attempt === 0 ? "open" : "") +
          "><summary>" +
          (r.kind === "standalone image" ? "Image" : stage(s.attempt)) +
          " · " +
          short(s.target) +
          " " +
          (s.attempt === r.selected ? "Selected" : "") +
          "</summary>" +
          (s.checks
            .map(
              (c, i) =>
                '<details data-key="check' +
                s.attempt +
                "-" +
                i +
                '" class="check"><summary><span>' +
                esc(c.name) +
                '</span><span class="muted">' +
                esc(c.source) +
                "</span><span>" +
                esc(c.change || "") +
                "</span><span>" +
                duration(c.seconds) +
                "</span>" +
                badge(c.status) +
                '</summary><div class="proof"><p>Initiator · Factory &nbsp; / &nbsp; Executor · ' +
                esc(c.executor || "Factory verifier") +
                "</p><p>" +
                (c.required ? "Required · " : "") +
                (s.attempt ? "Patch" : "Input") +
                " · " +
                short(s.target) +
                " &nbsp; / &nbsp; Profile · " +
                short(s.profile) +
                "</p><p>Evidence · <code>" +
                esc(c.ref) +
                "</code></p><p>" +
                Object.entries(c.counts || {})
                  .map(([k, v]) => v + " " + k)
                  .join(" · ") +
                "</p><p>" +
                esc(c.note) +
                "</p>" +
                (c.tests || [])
                  .map(
                    (t) =>
                      '<div class="line"><code>' +
                      esc([t.suite, t.name].filter(Boolean).join(".")) +
                      "</code>" +
                      (t.retry ? "<span>Retry " + esc(t.retry) + "</span>" : "") +
                      "<span>" +
                      duration(t.seconds) +
                      "</span>" +
                      badge(t.status) +
                      "</div>",
                  )
                  .join("") +
                "</div></details>",
            )
            .join("") || empty("No check evidence available. Execution is unknown.")) +
          "</details>",
      )
      .join("") +
    "<h2>Offline replay</h2>" +
    (replays
      .map(
        (p) =>
          '<div class="line">' +
          short(p.id) +
          badge(p.status) +
          words(p.comparison || (p.match ? "Matched" : "Different")) +
          " · " +
          duration(p.seconds) +
          "</div>",
      )
      .join("") || empty("No matching replay in the bounded history."))
  );
}
