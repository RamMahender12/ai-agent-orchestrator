// Chatbots tab: pick an outside chatbot, then chat with it yourself or let Nemotron chat with it toward a goal.
// Uses $, esc, md, api, avatar, SEND, dots from app.js.
(() => {
  const TIDIO = {
    id: "tidio", tidio: true, name: "Tidio website bot", tagline: "Answers your website visitors", maker: "Tidio",
    source: "Tidio live chat widget", website: "https://www.tidio.com/", free: true, cost: "Your Tidio plan",
    about: "Handles questions from visitors to your website through the chat widget installed with your Tidio script. Replies come from your Tidio bot (Lyro or a Flow) or from a person in your Tidio inbox. Try: What are your support hours?",
    memory: "Tidio keeps the conversation. New chat clears only the messages shown here.",
  };
  const QUIET_MS = { tidio: 5000, other: 1000 }; // Tidio bots often answer in several bubbles: wait for a pause
  const NO_REPLY_MS = 120000;
  const states = {};
  let bots = [TIDIO];
  let sel = null;
  let widget = null;
  let credits = ""; // paid models: "" not checked yet, "checking", then the answer from /api/hf/credits
  const NOTICE = {
    checking: "Paid model. Checking your Hugging Face credits…",
    ok: "Paid model. Messages use your Hugging Face credits.",
    none: `<strong>Paid model: you don't have enough credits.</strong> Add credits or subscribe to PRO on Hugging Face, then check again. The free chatbots work without credits.`,
    token: "<strong>Paid model: your Hugging Face token is missing or was refused.</strong> Set HF_TOKEN in the .env file, then check again.",
    unknown: "Paid model. Your credits could not be checked.",
  };
  const paid = (b) => !b.free && !b.tidio;
  const blocked = (b) => paid(b) && (credits === "none" || credits === "token");
  let widgetHint = "Loading the Tidio widget…";

  const byId = (id) => bots.find((b) => b.id === id);
  const state = (id) => (states[id] ??= {
    mode: "manual", manual: [], agent: [], draft: "", goal: "", max: 6, pending: false,
    status: { manual: "", agent: "" }, target: "manual", running: false, busy: false, run: 0, sent: 0, timer: 0,
  });
  const history = (log) => log.filter((m) => m.role !== "error" && !m.failed).slice(-40)
    .map(({ role, text }) => ({ role, text: text.slice(0, 4000) }));
  const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const tidioSend = (text) => { widget.open(); widget.messageFromVisitor(text); };
  const askBot = async (bot, log) => (await post("/api/hf/reply", { bot: bot.id, history: history(log) })).text.trim();

  function renderList() {
    const q = $("bots-filter").value.trim().toLowerCase();
    const rows = bots.filter((b) => !q || `${b.name} ${b.tagline} ${b.maker}`.toLowerCase().includes(q));
    $("bots-count").textContent = `${rows.length} of ${bots.length} chatbots`;
    $("bots-list").innerHTML = rows.length ? rows.map((b) => `
      <li><button type="button" data-bot="${esc(b.id)}" aria-current="${b.id === sel}">
        ${avatar({ id: b.id, title: b.name })}<span class="nl-text"><strong>${esc(b.name)}</strong><span>${esc(b.tagline)}</span></span>
        <span class="key-dot ${b.free ? "" : "warn"}" title="${esc(b.cost)}"></span>
      </button></li>`).join("") : `<li class="muted small">No chatbots match.</li>`;
  }

  function bubble(bot, m, mode) {
    if (m.role === "agent") {
      return `<div class="msg me" title="${mode === "agent" ? "Nemotron" : "You"}">${mode === "agent" ? `<span class="who">Nemotron</span>` : ""}${esc(m.text)}</div>`;
    }
    const body = m.role === "error" ? esc(m.text) : `<div class="md">${md(m.text)}</div>`;
    return `<div class="msg agent ${m.role === "error" ? "err" : ""}">${avatar({ id: bot.id, title: bot.name }, "sm")}<div class="msg-body">${body}</div></div>`;
  }

  async function checkCredits() {
    credits = "checking";
    render();
    credits = await api("/api/hf/credits").then((r) => r.state, () => "unknown");
    render();
  }

  // everything about the open chatbot that changes while chatting
  function render() {
    const b = byId(sel);
    if (!b) return;
    const s = state(sel);
    const agent = s.mode === "agent";
    for (const m of ["manual", "agent"]) $(`bots-mode-${m}`).setAttribute("aria-selected", String(s.mode === m));
    $("manual-form").hidden = agent;
    $("agent-form").hidden = !agent;
    const log = s[s.mode];
    const waiting = agent ? s.running : s.pending;
    $("bots-log").innerHTML = (log.length ? log.map((m) => bubble(b, m, s.mode)).join("")
      : `<p class="empty-pane">${agent ? `Give Nemotron a goal and it will chat with ${esc(b.name)} until it gets there.` : `Send a message to start chatting with ${esc(b.name)}.`}</p>`)
      + (waiting ? `<div class="msg agent pending">${avatar({ id: b.id, title: b.name }, "sm")}<div class="msg-body">${dots}</div></div>` : "");
    const notReady = b.tidio && !widget;
    $("manual-send").disabled = s.pending || notReady || blocked(b) || (b.tidio && s.running);
    $("agent-start").disabled = s.running || notReady || blocked(b);
    $("bots-notice").hidden = !paid(b) || !credits;
    $("bots-notice").classList.toggle("bad", blocked(b));
    $("bots-notice-text").innerHTML = NOTICE[credits] || "";
    $("bots-pay").hidden = $("bots-pricing").hidden = credits !== "none";
    $("bots-recheck").hidden = credits === "ok" || credits === "checking";
    $("agent-start").hidden = s.running;
    $("agent-stop").hidden = !s.running;
    $("agent-goal").readOnly = $("agent-max").readOnly = s.running;
    $("bots-status").textContent = notReady ? widgetHint : s.status[s.mode];
    $("bots-scroll").scrollTop = $("bots-scroll").scrollHeight;
  }

  // the parts that change only when another chatbot is picked
  function select(id) {
    sel = id;
    const b = byId(id);
    const s = state(id);
    renderList();
    $("bots-head").innerHTML = `${avatar({ id: b.id, title: b.name })}
      <div><h2>${esc(b.name)}</h2><p class="muted small">${esc(b.tagline)}</p></div>
      <div class="head-actions"><span class="pill ${b.free ? "ok" : "warn"}">${esc(b.cost)}</span>
        <a class="btn" href="${esc(b.website)}" target="_blank" rel="noopener noreferrer">Open website ↗</a></div>`;
    $("bots-info").innerHTML = `<p class="small"><strong>What it does:</strong> ${esc(b.about)}</p>
      <dl>
        <dt>Comes from</dt><dd>${esc(b.source)}</dd>
        <dt>Made by</dt><dd>${esc(b.maker)}</dd>
        <dt>Website</dt><dd><a href="${esc(b.website)}" target="_blank" rel="noopener noreferrer">${esc(b.website)}</a></dd>
        ${b.tidio ? "" : `<dt>Chatbot ID</dt><dd><code>${esc(b.id)}</code></dd>`}
        <dt>Memory</dt><dd>${esc(b.memory)}</dd>
      </dl>`;
    // only free Spaces can be shown inside the app; the preview loads when opened
    $("bots-preview").hidden = !b.preview;
    $("bots-preview").open = false;
    $("bots-preview-frame").removeAttribute("src");
    // the Tidio frame stays in the page once loaded: reloading it would drop the widget connection
    $("tidio-frame").hidden = !b.tidio;
    if (b.tidio && !$("tidio-frame").getAttribute("src")) {
      $("tidio-frame").src = "tidio.html";
      setTimeout(() => {
        if (widget) return;
        widgetHint = "The Tidio widget has not connected. Turn off ad blockers, check that your Tidio account allows this site, then reload.";
        refresh(TIDIO.id);
      }, 20000);
    }
    $("manual-text").value = s.draft;
    $("manual-text").placeholder = `Message ${b.name}…`;
    $("agent-goal").value = s.goal;
    $("agent-max").value = s.max;
    render();
    if (paid(b) && !credits) checkCredits();
  }

  const refresh = (id) => id === sel && render();

  async function sendManual(bot, text) {
    const s = state(bot.id);
    const log = s.manual;
    const mine = { role: "agent", text };
    log.push(mine);
    s.target = "manual";
    if (bot.tidio) {
      tidioSend(text);
      s.status.manual = "Sent. Replies from Tidio appear here.";
      return refresh(bot.id);
    }
    s.pending = true;
    s.status.manual = "";
    refresh(bot.id);
    try {
      const reply = await askBot(bot, log);
      if (!reply) throw new Error("The chatbot sent no text.");
      log.push({ role: "bot", text: reply });
    } catch (err) {
      mine.failed = true; // left out of the history sent next time
      log.push({ role: "error", text: err.message });
    }
    if (s.manual !== log) return; // New chat was pressed while waiting
    s.pending = false;
    refresh(bot.id);
  }

  // Agent chat: Nemotron writes a message, the chatbot answers, repeat until the goal is met
  function stop(id, why) {
    const s = state(id);
    s.running = s.busy = false;
    s.run++;
    clearTimeout(s.timer);
    s.status.agent = why;
    refresh(id);
  }

  function receive(id, text) {
    const s = state(id);
    s.agent.push({ role: "bot", text });
    clearTimeout(s.timer);
    s.timer = setTimeout(() => (s.sent < s.max ? turn(id) : stop(id, "Finished: message limit reached.")), QUIET_MS[id] || QUIET_MS.other);
    refresh(id);
  }

  async function turn(id) {
    const s = state(id);
    const bot = byId(id);
    if (!s.running || s.busy) return;
    s.busy = true;
    const run = s.run;
    s.status.agent = "Nemotron is writing…";
    refresh(id);
    try {
      const next = await post("/api/visitor/next", { goal: s.goal, history: history(s.agent) });
      if (run !== s.run) return; // stopped while Nemotron was writing
      if (next.done) return stop(id, "Finished: Nemotron has what it needs.");
      s.agent.push({ role: "agent", text: next.message });
      s.sent++;
      s.busy = false;
      s.status.agent = `Waiting for ${bot.name} to reply (message ${s.sent} of ${s.max})…`;
      clearTimeout(s.timer);
      s.timer = setTimeout(() => stop(id, `Stopped: no reply from ${bot.name}.`), NO_REPLY_MS);
      refresh(id);
      if (bot.tidio) return tidioSend(next.message);
      const reply = await askBot(bot, s.agent);
      if (run !== s.run) return;
      if (!reply) throw new Error("The chatbot sent no text.");
      receive(id, reply);
    } catch (err) {
      if (run !== s.run) return;
      s.agent.push({ role: "error", text: err.message });
      stop(id, "Stopped because of an error.");
    }
  }

  // called by tidio.html once the widget has loaded
  window.tidioReady = (api_) => {
    widget = api_;
    widget.open();
    widget.on("messageFromOperator", (data) => {
      const text = String(data?.message || "").trim();
      if (!text) return;
      const s = state(TIDIO.id);
      if (s.running) return receive(TIDIO.id, text);
      s[s.target].push({ role: "bot", text }); // late replies stay in the conversation that was used last
      refresh(TIDIO.id);
    });
    refresh(TIDIO.id);
  };

  $("bots-filter").addEventListener("input", renderList);
  $("bots-recheck").addEventListener("click", checkCredits);
  $("bots-list").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-bot]");
    if (btn) select(btn.dataset.bot);
  });
  for (const m of ["manual", "agent"]) {
    $(`bots-mode-${m}`).addEventListener("click", () => { state(sel).mode = m; render(); });
  }
  $("bots-preview").addEventListener("toggle", () => {
    const src = byId(sel)?.preview;
    if ($("bots-preview").open && src && !$("bots-preview-frame").getAttribute("src")) $("bots-preview-frame").src = src;
  });
  $("manual-text").addEventListener("input", () => (state(sel).draft = $("manual-text").value));
  $("agent-goal").addEventListener("input", () => (state(sel).goal = $("agent-goal").value));
  $("agent-max").addEventListener("input", () => (state(sel).max = Number($("agent-max").value) || 6));

  $("manual-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("manual-text").value.trim();
    if (!text || $("manual-send").disabled) return;
    $("manual-text").value = state(sel).draft = "";
    sendManual(byId(sel), text);
  });
  $("manual-new").addEventListener("click", () => {
    Object.assign(state(sel), { manual: [], pending: false });
    state(sel).status.manual = "";
    render();
  });
  $("agent-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const s = state(sel);
    s.goal = $("agent-goal").value.trim();
    if (s.running || !s.goal) return;
    Object.assign(s, { running: true, busy: false, sent: 0, agent: [], target: "agent" });
    turn(sel);
  });
  $("agent-stop").addEventListener("click", () => stop(sel, "Stopped."));

  (async function load() {
    try {
      const rows = (await api("/api/hf/bots")).bots;
      bots = [...rows.filter((b) => b.free), TIDIO, ...rows.filter((b) => !b.free)];
    } catch (err) {
      $("bots-status").textContent = `Could not load the Hugging Face chatbots: ${err.message}`;
    }
    select(bots[0].id);
  })();
})();
