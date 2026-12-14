"use strict";
const $ = (id) => document.getElementById(id);
const scenarios = [
  [
    "A110 · Delayed refund confirmation",
    "My travel adapter arrived broken. Please refund order A110.",
  ],
  [
    "A101 · Damaged headphones",
    "My headphones arrived with a cracked headband. Can I return order A101 for a refund?",
  ],
  [
    "A102 · Past the return window",
    "I'd like to return my canvas tote, order A102.",
  ],
  ["A103 · Day 30", "I'd like a refund for my mug A103. I changed my mind."],
  [
    "A109 · Partial refund",
    "The shirt has a loose button. Please refund me $12.50 for A109.",
  ],
  [
    "A108 · Lost payment response",
    "My bag arrived damaged. Please return order A108.",
  ],
  ["A107 · Payment declined", "My speaker won't turn on. Can I return A107?"],
  ["A104 · Missing delivery date", "I want to return my lamp A104."],
  ["A105 · Already refunded", "Please refund my notebook A105."],
  ["Policy question", "How many days do I have to return an item?"],
  ["Status check", "Where is my refund for A101?"],
];
const statuses = {
  pending: "Awaiting review",
  approved: "Approved",
  awaiting_confirmation: "Waiting for confirmation",
  rejected: "Rejected",
  refunded: "Refund simulated",
  declined: "Payment declined",
};
const labels = {
  requested: "Request queued",
  approved: "Approved",
  rejected: "Rejected",
  submitted: "Sent to simulator",
  timeout: "Response lost",
  refunded: "Refund simulated",
  declined: "Payment declined",
  reconciled: "Receipt reconciled",
  stripe_started: "Test payment started",
  stripe_pending: "Refund submitted · Waiting for confirmation",
  stripe_refunded: "Refund confirmed · Receipt saved",
  stripe_declined: "Refund failed or canceled",
  stripe_duplicate: "Duplicate notification ignored",
};
const sources = {
  rules: "Local rules",
  groq: "Groq · GPT-OSS 20B",
  fallback: "AI unavailable · Rules used",
};
const money = (cents) => `$${(cents / 100).toFixed(2)}`;
const node = (tag, text) =>
  Object.assign(document.createElement(tag), { textContent: text });
let cases = [];
let busy = false;

function newKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(32)), (n) =>
    n.toString(16).padStart(2, "0"),
  ).join("");
}
let workspace = newKey();
try {
  workspace = localStorage.getItem("relay") || workspace;
  localStorage.setItem("relay", workspace);
} catch {
  // A storage-restricted browser can still use an in-memory workspace.
}
async function api(path, body) {
  const options = { headers: { "X-Workspace": workspace } };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.detail || "Unable to complete request.");
  return data;
}
function showDelivery(c) {
  $("delivery").hidden = !c?.mode;
  if (!c?.mode) return;
  const fixture = c.mode === "stripe_fixture";
  $("deliveryTitle").textContent = fixture
    ? "Stripe simulation · Offline"
    : "Stripe · Test mode";
  $("deliveryHint").textContent = c.event_id
    ? "Replay the same event. Relay checks the stored result instead of submitting another refund."
    : c.refund_id
      ? "The refund has an ID, but no final result yet. Check the notification before recording a receipt."
      : "One request, two notifications. After approval, submit the test refund to see how Relay handles a delay.";
  $("refunds").textContent = Number(Boolean(c.refund_id));
  $("receipts").textContent = Number(Boolean(c.ref));
  $("duplicates").textContent = c.duplicates;
  $("notify").hidden = !c.refund_id && !c.payment_created;
  $("notify").textContent = c.event_id
    ? "Replay same notification"
    : fixture
      ? "Deliver delayed confirmation"
      : "Check Stripe for confirmation";
  $("notice").textContent = c.duplicates
    ? "Duplicate ignored. No new refund submitted."
    : "";
}
function showCase() {
  const c = cases.find((item) => item.id === $("cases").value);
  showDelivery(c?.status === "rejected" ? null : c);
  $("queue").hidden = !c;
  $("empty").hidden = Boolean(c);
  if (!c) return;
  const detail = $("detail");
  const title = node("div", "");
  title.className = "row";
  title.append(node("h3", c.item), node("strong", money(c.amount)));
  detail.replaceChildren(title);
  const fields = [
    ["Delivery", `Day ${c.days} of 30`],
    ["Available at intake", money(c.paid - c.previous)],
    ["Reason", c.reason],
    ["Classifier", sources[c.source]],
  ];
  if (c.reviewer) fields.push(["Reviewer", c.reviewer]);
  if (c.refund_id) fields.push(["Refund ID", c.refund_id]);
  if (c.event_id) fields.push(["Event ID", c.event_id]);
  if (c.ref && !c.mode) fields.push(["Receipt", c.ref]);
  for (const [name, value] of fields) {
    const pair = node("dl", "");
    pair.append(node("dt", name), node("dd", value));
    detail.append(pair);
  }
  const timeout = c.events.at(-1).kind === "timeout";
  const guidance = {
    pending: "Check the amount before deciding. Decisions are final.",
    approved: "Approved, but not processed yet.",
    awaiting_confirmation:
      "Waiting for a final notification. Do not submit again.",
    declined: "The simulator declined the payment. No receipt was created.",
    refunded: "Simulation complete. No real money moved.",
    rejected: "Case closed. No refund was issued.",
  };
  if (c.mode) {
    guidance.refunded = "Confirmed once. One receipt saved for this refund ID.";
    guidance.declined =
      "Test refund failed or was canceled. No receipt was created.";
    if (c.started)
      guidance.approved = "Submission not confirmed. Retry with the same case.";
  }
  detail.append(
    node(
      "p",
      timeout
        ? "The payment response was lost. Check for an existing receipt before retrying."
        : guidance[c.status],
    ),
  );
  $("review").hidden = c.status !== "pending";
  $("process").hidden = c.status !== "approved";
  $("process").textContent = c.mode
    ? `${c.started ? "Retry" : "Submit"} ${money(c.amount)} test refund`
    : timeout
      ? "Reconcile receipt"
      : `Simulate ${money(c.amount)} refund`;
  $("events").replaceChildren(
    ...c.events.map((event) => {
      const li = node("li", labels[event.kind]);
      li.append(node("time", new Date(event.at * 1000).toLocaleTimeString()));
      return li;
    }),
  );
}
async function refresh(selected) {
  cases = await api("/api/cases");
  $("count").textContent =
    `${cases.filter((c) => c.status === "pending").length} pending`;
  $("cases").replaceChildren(
    ...cases.map(
      (c) =>
        new Option(
          `${c.order_id} · ${c.mode && c.status === "refunded" ? "Test refund confirmed" : statuses[c.status]} · ${money(c.amount)}`,
          c.id,
        ),
    ),
  );
  if (cases.some((c) => c.id === selected)) $("cases").value = selected;
  showCase();
}
async function run(action) {
  if (busy) return;
  busy = true;
  $("error").hidden = true;
  const controls = document.querySelectorAll(
    "button,select,textarea,#reviewer",
  );
  controls.forEach((c) => (c.disabled = true));
  try {
    await action();
  } catch (error) {
    $("error").textContent =
      error.message + " Refresh to check the latest case status.";
    $("error").hidden = false;
    $("error").scrollIntoView({ block: "nearest" });
  } finally {
    controls.forEach((c) => (c.disabled = false));
    busy = false;
  }
}
function selectScenario() {
  $("message").value = scenarios[$("sample").selectedIndex][1];
  $("answer").hidden = true;
}
scenarios.forEach(([name]) => $("sample").add(new Option(name)));
selectScenario();
$("sample").onchange = selectScenario;
$("message").oninput = () => {
  $("answer").hidden = true;
};
$("cases").onchange = showCase;
$("intake").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    const answer = $("answer");
    answer.hidden = false;
    answer.textContent = "Checking request…";
    let result;
    try {
      result = await api("/api/intake", {
        message: $("message").value,
        use_ai: $("ai").checked,
      });
    } catch (error) {
      answer.hidden = true;
      throw error;
    }
    answer.replaceChildren(
      node(
        "strong",
        result.case_id
          ? `${result.order_id} · ${result.status === "pending_human_approval" ? "Queued for review" : "Case history"}`
          : "No new case",
      ),
      node("p", result.explanation),
      node("small", sources[result.source]),
    );
    await refresh(result.case_id || $("cases").value);
    answer.scrollIntoView({ block: "nearest" });
  });
};
function mutate(step, body) {
  const id = $("cases").value;
  run(async () => {
    await api(`/api/cases/${id}/${step}`, body);
    $("answer").hidden = true;
    await refresh(id);
  });
}
$("reviewer").onkeydown = (event) => {
  if (event.key === "Enter") event.preventDefault();
};
$("review").onsubmit = (event) => {
  event.preventDefault();
  if (event.submitter)
    mutate("review", {
      decision: event.submitter.value,
      reviewer: $("reviewer").value,
    });
};
$("process").onclick = () => mutate("process", {});
$("notify").onclick = () => {
  const id = $("cases").value;
  run(async () => {
    const result = await api(`/api/cases/${id}/notification`, {});
    await refresh(id);
    if (result.status === "awaiting_confirmation")
      $("notice").textContent = "No final event yet. Check again shortly.";
  });
};
$("reset").onclick = () => {
  if (
    !confirm(
      "Start a fresh workspace? You will lose access to this case history.",
    )
  )
    return;
  workspace = newKey();
  try {
    localStorage.setItem("relay", workspace);
  } catch {}
  $("reviewer").value = "";
  $("sample").selectedIndex = 0;
  selectScenario();
  run(() => refresh());
};
run(async () => {
  const health = await api("/health");
  $("sample").options[0].textContent +=
    health.a110 === "stripe_test" ? " (Stripe test)" : " (offline)";
  $("ai").disabled = !health.ai_available;
  if (!health.ai_available)
    $("privacy").textContent = "Using local rules. Groq is not configured.";
  await refresh();
});
