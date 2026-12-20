import { historyView, pages } from "./history.js";
import { agents, timeline } from "./activity.js";
import { verification } from "./verify.js";
const $ = (s) => document.querySelector(s),
  main = $("#main");
const icons = {
  menu: "M3 4h18v16H3z M9 4v16",
  runs: "M4 5h16M4 12h16M4 19h16",
  sun: "M7 12a5 5 0 1 0 10 0a5 5 0 1 0-10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
  moon: "M21 14A10 10 0 0 1 10 3a9 9 0 1 0 11 11Z",
  repo: "M5 3h14v18H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 17h16M8 7v5l2-1 2 1V7",
  summary: "M3 4h18v16H3zM3 10h18M10 10v10",
  verify: "M12 2 3 6v6q1 6 9 10 8-4 9-10V6zM8 12l3 3 5-6",
  agents: "M9 3h6v6H9zM3 16h6v5H3zM15 16h6v5h-6zM12 9v4M6 16v-3h12v3",
  timeline: "M4 4v16M8 6h6M10 12h10M8 18h8",
  alert: "M12 3 2 21h20zM12 10v4m0 3v.2",
  box: "M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10",
  arrow: "M9 5l7 7-7 7",
  check: "M4 12l5 5L20 6",
  fail: "M6 6l12 12M18 6 6 18",
  wait: "M12 7v5l3 2M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0",
  stop: "M5 5l14 14M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0",
};
const icon = (k) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' + icons[k] + '"/></svg>';
const esc = (v) => String(v ?? "—").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const words = (s) => esc(s).replaceAll("_", " ");
const short = (s) => (s ? '<code title="' + esc(s) + '">' + esc(s.slice(0, 12)) + "</code>" : "—");
const duration = (n) =>
  n == null
    ? "—"
    : n < 60
      ? n.toFixed(1) + "s"
      : Math.floor(n / 60) + "m " + Math.floor(n % 60) + "s";
const badge = (s) =>
  '<span class="badge ' +
  esc(s) +
  '">' +
  icon(
    { passed: "check", success: "check", failed: "fail", blocked: "stop", rejected: "fail" }[s] ||
      "wait",
  ) +
  words(s) +
  "</span>";
const empty = (s) => '<p class="empty">' + esc(s) + "</p>";
const attr = (k, v) => "<div><dt>" + k + "</dt><dd>" + v + "</dd></div>";
const [secret, initial] = location.hash.slice(1).split("/");
const lan = location.protocol === "https:";
if (lan && document.body.dataset.initial && !location.search)
  history.replaceState(null, "", "?run=" + encodeURIComponent(document.body.dataset.initial));
if (!lan && secret && secret !== "main") {
  sessionStorage.auth = secret;
  history.replaceState(null, "", initial ? "?run=" + encodeURIComponent(initial) : "/");
}
const url = () => new URLSearchParams(location.search);
const href = (key, tab = "summary", n = 0) =>
  "?run=" + encodeURIComponent(key) + "&amp;tab=" + tab + (n ? "&amp;attempt=" + n : "");
function theme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  $("#theme").innerHTML = icon(dark ? "sun" : "moon");
}
theme(
  localStorage.theme
    ? localStorage.theme === "dark"
    : matchMedia("(prefers-color-scheme:dark)").matches,
);
$("#theme").onclick = () => {
  const dark = !document.documentElement.classList.contains("dark");
  theme(dark);
  localStorage.theme = dark ? "dark" : "light";
};
$("#menu").innerHTML = icon("menu");
const narrow = matchMedia("(max-width:800px)");
function navigation(toggle) {
  document.body.classList.toggle("toggle", toggle);
  $("#menu").setAttribute("aria-expanded", String(narrow.matches ? toggle : !toggle));
  if (!narrow.matches) localStorage.compact = String(toggle);
}
navigation(!narrow.matches && localStorage.compact === "true");
narrow.onchange = () => navigation(!narrow.matches && localStorage.compact === "true");
$("#menu").onclick = () => {
  navigation(!document.body.classList.contains("toggle"));
  if (narrow.matches && document.body.classList.contains("toggle")) $("#nav a").focus();
};
document.addEventListener("keydown", (e) => {
  if (narrow.matches && e.key === "Escape") {
    navigation(false);
    $("#menu").focus();
  }
});
function summary(r) {
  const p = r.patch;
  const last = r.verification.stages.at(-1);
  const issues = last.requirements.filter((q) => q.status !== "passed");
  const failures = last.checks.filter((c) =>
    ["failed", "blocked", "timeout", "error"].includes(c.status),
  );
  const reason = [r.reason && words(r.reason), r.action && "Next action · " + words(r.action)]
    .filter(Boolean)
    .join(" · ");
  return (
    "<h2>Run details</h2><dl>" +
    attr("Repository", esc(r.repo)) +
    attr("Checkout", short(r.checkout)) +
    attr("Baseline", short(r.base)) +
    attr("Run ID", "<code>" + esc(r.id) + "</code>") +
    attr("Provider", esc(r.provider)) +
    attr("Elapsed", duration(r.elapsed)) +
    attr("Repair budget", r.remaining == null ? "Not recorded" : r.remaining + " remaining") +
    attr("Latest review", words(r.review)) +
    "</dl>" +
    (r.events.length && ["running", "verifying", "queued"].includes(r.status)
      ? '<p class="line">Latest observation · ' +
        words(r.events.at(-1).action) +
        " · " +
        esc(new Date(r.events.at(-1).time).toLocaleString()) +
        "</p>"
      : "") +
    (reason ? '<p class="notice">' + reason + "</p>" : "") +
    (last.attempt && (issues.length || failures.length)
      ? '<section class="gaps"><h2>Latest attempt · evidence gaps</h2>' +
        issues
          .map(
            (q) =>
              '<div class="line">' +
              badge(q.status) +
              "<b>" +
              esc(q.id) +
              "</b>" +
              esc(q.title) +
              "<code>" +
              esc(q.check || "Unmapped") +
              "</code></div>",
          )
          .join("") +
        failures
          .map(
            (c) =>
              '<div class="line">' +
              badge(c.status) +
              esc(c.source) +
              " · " +
              esc(c.name) +
              "</div>",
          )
          .join("") +
        '<a class="line" href="' +
        href(r.id, "verify", last.attempt) +
        '">Inspect latest verification →</a></section>'
      : "") +
    (r.kind === "standalone image"
      ? "<h2>Image identity</h2><dl>" +
        attr("Image", short(r.image)) +
        attr("Platform", esc(r.platform)) +
        attr("Service UID", esc(r.uid)) +
        attr("Candidate eligible", "No") +
        "</dl>"
      : "") +
    (r.selected
      ? "<h2>Selected candidate</h2><dl>" +
        attr("Attempt", r.selected || "—") +
        attr("Patch", short(r.patch_id)) +
        attr("Candidate tree", short(r.candidate)) +
        attr("Scope", esc(r.scope)) +
        "</dl>"
      : "") +
    (r.findings.length
      ? "<h2>Findings &amp; corrections</h2>" +
        r.findings
          .map(
            (f) =>
              '<div class="line">' +
              short(f.id) +
              (f.link
                ? "Unverified correction · " +
                  short(f.fix) +
                  '<a href="' +
                  href(f.link) +
                  '">Confirmation run</a>'
                : esc(f.priority) +
                  " " +
                  badge(f.confirmation) +
                  words(f.action) +
                  f.evidence
                    .map(
                      (c) =>
                        '<a href="' + href(c.id) + '">Confirmation ' + badge(c.status) + "</a>",
                    )
                    .join("") +
                  (f.authorized
                    ? '<a href="' + href(f.authorized) + '">Authorized check</a>'
                    : "") +
                  f.repairs
                    .map(
                      (x) =>
                        '<a href="' +
                        href(r.id, "summary", x.attempt) +
                        '">Attempt ' +
                        x.attempt +
                        "</a>" +
                        short(x.candidate) +
                        " Recheck " +
                        badge(x.recheck),
                    )
                    .join("")) +
              "</div>",
          )
          .join("")
      : "") +
    (!r.selected
      ? ""
      : lan
        ? "<h2>Changes</h2>" +
          empty(
            p.notice ||
              p.files +
                (p.files === 1 ? " file · +" : " files · +") +
                p.added +
                " −" +
                p.removed +
                " lines · Open locally for the saved diff.",
          )
        : "<h2>Saved patch</h2>" +
          (p.notice
            ? empty(p.notice)
            : '<div class="panel"><div class="line">' +
              icon("repo") +
              p.files.map(esc).join(", ") +
              '</div><pre tabindex="0" aria-label="Saved Git diff">' +
              p.text
                .trimEnd()
                .split("\n")
                .map(
                  (t) =>
                    '<span class="' +
                    (t.startsWith("+")
                      ? "add"
                      : t.startsWith("-")
                        ? "del"
                        : t.startsWith("@@")
                          ? "hunk"
                          : "") +
                    '">' +
                    esc(t) +
                    "</span>",
                )
                .join("") +
              "</pre></div>"))
  );
}
const tabs = {
  summary: ["Summary", summary],
  verify: ["Verification", verification],
  agents: ["Agents", agents],
  timeline: ["Timeline", timeline],
};
const events = new Map();
let cursor = "",
  gap = false;
async function activity(r) {
  if (r.kind !== "standalone image") {
    const p = await api(r.id + "/events?cursor=" + cursor);
    if (
      cursor &&
      (cursor.split("-")[0] !== p.cursor.split("-")[0] ||
        Number(p.cursor.split("-")[1]) < Number(cursor.split("-")[1]))
    )
      events.clear();
    cursor = p.cursor;
    gap ||= p.gap;
    for (const e of p.events) if (!events.has(e.id)) events.set(e.id, e);
    if (events.size > 2000) {
      gap = true;
      while (events.size > 2000) events.delete(events.keys().next().value);
    }
    r.gap = gap || p.more;
  }
  r.events = [...events.values()].sort((a, b) => Date.parse(a.time) - Date.parse(b.time));
}
function detail(r) {
  const tab = Object.hasOwn(tabs, url().get("tab")) ? url().get("tab") : "summary";
  $("#crumb").innerHTML =
    '<a href="/">All runs</a>' + icon("arrow") + esc(r.repo) + icon("arrow") + short(r.id);
  return (
    '<div class="title"><h1>' +
    esc(r.task) +
    '</h1><div class="decision">' +
    (r.kind === "standalone image"
      ? "Standalone · ineligible"
      : r.kind === "verification"
        ? "Verification · " + words(r.mode)
        : "Delivery · " + words(r.kind)) +
    " " +
    badge(r.status) +
    "</div></div>" +
    '<nav class="tabs" aria-label="Run views">' +
    Object.entries(tabs)
      .map(
        ([k, [name]]) =>
          "<a " +
          (tab === k ? 'aria-current="page"' : "") +
          ' href="' +
          href(r.id, k, r.selected) +
          '">' +
          icon(k) +
          name +
          "</a>",
      )
      .join("") +
    "</nav>" +
    (r.selected
      ? '<div class="attempts"><label>Inspect <select id="attempt">' +
        r.attempts
          .map(
            (s, i) =>
              '<option value="' +
              (i + 1) +
              '" ' +
              (r.selected === i + 1 ? "selected" : "") +
              ">" +
              (i ? "Repair " + i : "Initial attempt") +
              (r.selected === i + 1 ? "" : " · " + words(s)) +
              "</option>",
          )
          .join("") +
        "</select></label>" +
        badge(r.attempts[r.selected - 1]) +
        "<span>" +
        duration(r.attempt_seconds) +
        "</span></div>"
      : r.kind === "standalone image"
        ? ""
        : empty("No candidate recorded yet.")) +
    (r.gap ? empty("Activity history incomplete or replaced.") : "") +
    tabs[tab][1](r)
  );
}
let snapshot;
async function api(path) {
  const headers = lan ? {} : { Authorization: "Bearer " + sessionStorage.auth };
  if (!lan && snapshot?.path === path) headers["If-None-Match"] = snapshot.etag;
  const response = await fetch("/api/" + path, { headers, signal: AbortSignal.timeout(8000) });
  if (lan && [401, 403].includes(response.status)) leave();
  if (response.status === 304) return snapshot.data;
  if (!response.ok)
    throw Error(
      response.status === 403
        ? "Session expired. Open the current link printed by factory ui."
        : response.status === 404
          ? "Evidence missing, malformed or over the size limit."
          : "State temporarily unavailable.",
    );
  const data = await response.json();
  if (!lan && !path.includes("/events?"))
    snapshot = { path, data, etag: response.headers.get("etag") };
  return data;
}
const view = Object.hasOwn(pages, url().get("view")) ? url().get("view") : "runs";
const id = url().get("run");
$("#nav").innerHTML = Object.entries(pages)
  .map(
    ([k, [title, symbol]]) =>
      '<a href="?view=' +
      k +
      '" ' +
      (view === k ? 'aria-current="page"' : "") +
      ' aria-label="' +
      title +
      '">' +
      icon(symbol) +
      "<span>" +
      title +
      "</span></a>",
  )
  .join("");
if (!id) $("#crumb").textContent = "Workspace  /  " + pages[view][0];
let previous,
  selected = Number(url().get("attempt")) || 0;
function render(html) {
  if (html === previous) return;
  const focus = document.activeElement;
  const patch = $("pre");
  const patchScroll = patch && [patch.scrollLeft, patch.scrollTop];
  const field = focus.closest("#filters select")?.name;
  const focusedId = focus.id;
  const focusedLink = focus.closest("a")?.getAttribute("href");
  const left = $(".scroll")?.scrollLeft;
  const key = focus.closest("details")?.dataset.key;
  const opened = new Map(
    [...main.querySelectorAll("details")].map((el) => [el.dataset.key, el.open]),
  );
  const filter = $("#filter")?.value;
  const top = scrollY;
  previous = html;
  main.innerHTML = html;
  main.querySelectorAll("details").forEach((d, i) => {
    d.dataset.key ||= "detail" + i;
    if (opened.has(d.dataset.key)) d.open = opened.get(d.dataset.key);
    if (key === d.dataset.key) d.querySelector("summary").focus({ preventScroll: true });
  });
  if ($("#filters"))
    $("#filters").onchange = (e) => {
      location.search = new URLSearchParams(new FormData(e.currentTarget));
    };

  if ($("#layout")) {
    $("#layout").setAttribute("aria-pressed", main.classList.contains("list"));
    $("#layout").onclick = (e) =>
      e.target.setAttribute("aria-pressed", main.classList.toggle("list"));
  }
  if ($("#filter")) {
    const field = $("#filter");
    field.onchange = () =>
      document
        .querySelectorAll("[data-type]")
        .forEach((v) => (v.hidden = field.value !== "all" && field.value !== v.dataset.type));
    if (filter && [...field.options].some((o) => o.value === filter)) {
      field.value = filter;
      field.onchange();
    }
  }
  if ($("#attempt"))
    $("#attempt").onchange = (e) => {
      const q = url();
      q.set("attempt", e.target.value);
      location.search = q;
    };
  if (left && $(".scroll")) $(".scroll").scrollLeft = left;
  if (focusedLink)
    [...main.querySelectorAll("a")]
      .find((a) => a.getAttribute("href") === focusedLink)
      ?.focus({ preventScroll: true });
  if (patchScroll && $("pre")) {
    $("pre").scrollTo(...patchScroll);
    if (patch === focus) $("pre").focus({ preventScroll: true });
  }
  if (field) document.getElementsByName(field)[0]?.focus({ preventScroll: true });
  if (focusedId) document.getElementById(focusedId)?.focus({ preventScroll: true });
  if (top) scrollTo(0, top);
}

let timer,
  loading = false,
  again = false;
function leave() {
  document.documentElement.hidden = true;
  document.body.replaceChildren();
  location.replace("/");
}
async function session(path) {
  const response = await fetch("/" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal: AbortSignal.timeout(5000),
  });
  if (response.status === 401 || response.status === 403) return leave();
  if (!response.ok) throw Error();
}
if (lan) {
  $("header").insertAdjacentHTML(
    "afterend",
    '<div id="lan"><strong>LAN</strong><span id="updated">Waiting for update</span><button>Sign out</button></div>',
  );
  $("#lan button").onclick = async () => {
    try {
      await session("signout");
      leave();
    } catch {
      $("#issue").hidden = false;
      $("#issue").textContent = "Sign-out unconfirmed. Retry or revoke access in the terminal.";
    }
  };
  let last = 0;
  function active(e) {
    if (e.isTrusted && !document.hidden && Date.now() - last >= 30000) {
      last = Date.now();
      session("active").catch(() => {
        last = 0;
      });
    }
  }
  for (const event of ["pointerdown", "keydown", "wheel", "touchstart"])
    addEventListener(event, active, { passive: true });
  addEventListener("pagehide", () => (document.documentElement.hidden = true));
  addEventListener("pageshow", (e) => {
    if (e.persisted) load();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) document.documentElement.hidden = true;
    else load();
  });
}
async function load() {
  clearTimeout(timer);
  if (lan && document.hidden) return;
  if (loading) {
    again = true;
    return;
  }
  loading = true;
  try {
    const r = await api(id ? encodeURIComponent(id) + "?attempt=" + selected : "runs?" + url());
    if (id) {
      selected = r.selected;
      if (selected && !url().get("attempt")) {
        const q = url();
        q.set("attempt", selected);
        history.replaceState(null, "", "?" + q);
      }
      await activity(r);
    }
    if (lan && !document.hidden && !again) {
      document.documentElement.hidden = false;
      $("#updated").textContent = "Updated " + new Date().toLocaleTimeString();
    }
    render(id ? detail(r) : historyView(r, view));
    if ($("#connection").textContent !== "Connected") $("#connection").textContent = "Connected";
    $("#connection").classList.remove("lost");
    $("#issue").hidden = true;
    $("#connection").title = "Polling local state every two seconds";
  } catch (e) {
    if (lan && document.documentElement.hidden && !document.hidden && !again) {
      location.reload();
      return;
    }
    $("#connection").textContent = "Disconnected";
    $("#connection").classList.add("lost");
    $("#issue").hidden = false;
    $("#issue").textContent = e.message + " Showing the last available view. Retrying…";
    $("#connection").title = e.message;
    if (!previous) main.innerHTML = empty(e.message);
  } finally {
    loading = false;
    timer = setTimeout(load, again ? 0 : 2000);
    again = false;
  }
}
load();
export { esc, short, words, badge, empty, duration, icon, attr, href, url };
