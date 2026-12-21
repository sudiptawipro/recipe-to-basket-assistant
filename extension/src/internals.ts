// Under the hood: a live view of what the backend does for each step in the side panel.
// It reads the masked event stream; it can't change anything.
(() => {
  type Lane = "user" | "api" | "harness" | "model" | "retailer";
  type AgentEvent = {
    id: string; run_id: string; session_id: string | null; seq: number; ts_ms: number;
    kind: string; lane: Lane; name: string; status: string | null; state: string | null;
    duration_ms: number | null; detail: Record<string, unknown>;
  };
  type SessionRow = { session_id: string; title: string; state: string; retailer: string | null; runs: number };
  type ToolRow = { name: string; allowed_now: boolean; allowed_states: string[]; writes: boolean };

  const api = "http://127.0.0.1:8000";
  const STATES = [
    "REQUEST_RECEIVED", "RECIPE_READY", "INGREDIENTS_AWAITING_CONFIRMATION", "INGREDIENTS_CONFIRMED",
    "PANTRY_CHECKED", "RETAILER_SELECTED", "PRODUCTS_AWAITING_CONFIRMATION", "PRODUCTS_CONFIRMED",
    "CART_UPDATED", "CART_VERIFIED", "AWAITING_ORDER_APPROVAL", "ORDER_SUBMITTED", "ORDER_CONFIRMED",
  ];
  const APPROVAL_NAMES: Record<string, string> = {
    ingredients_confirmed: "the ingredients",
    cart_update_approved: "the cart update",
    order_approved: "the order",
  };

  const $ = <T extends HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;
  const timeline = $<HTMLElement>("#timeline");
  const picker = $<HTMLSelectElement>("#session-pick");
  const connection = $<HTMLElement>("#connection");
  const layout = $<HTMLElement>(".layout");

  const pinned = new URLSearchParams(location.search).get("session") ?? "";
  let follow = !pinned;
  let shown = pinned;
  let replaying = false;
  let replayTimer = 0;
  const bySession = new Map<string, AgentEvent[]>();
  const pendingByRun = new Map<string, AgentEvent[]>(); // events sent before their session existed
  const runSession = new Map<string, string>();
  const seen = new Set<string>();
  let sessions: SessionRow[] = [];
  let selectedChip: HTMLElement | null = null;

  function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function getJson<T>(path: string): Promise<T> {
    const response = await fetch(`${api}${path}`);
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return await response.json() as T;
  }

  const str = (value: unknown): string => (value === null || value === undefined ? "" : String(value));
  const ms = (value: number | null): string => (value === null ? "" : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`);

  // ---- text for each kind of event -------------------------------------------------------

  function describe(event: AgentEvent): { title: string; note: string; thought?: string } {
    const d = event.detail;
    switch (event.kind) {
      case "run_start": return { title: event.name, note: "You pressed this in the side panel" };
      case "run_end": return {
        title: event.status === "succeeded" ? "Done" : `Ended: ${str(event.status)}`,
        note: `${ms(event.duration_ms)} · ${str(d.tool_calls)} tool calls · ${str(d.model_calls)} model calls`,
      };
      case "tool_start": return { title: event.name, note: `Call ${str(d.call)} of ${str(d.budget)} allowed` };
      case "tool_end": return { title: event.name, note: `${str(event.status)} · ${ms(event.duration_ms)}` };
      case "tool_refused": return { title: `Refused: ${event.name}`, note: str(d.rule) };
      case "model_call": return {
        title: `Model: ${event.name}`,
        note: `${str(d.schema)} · ${str(event.status)} · ${ms(event.duration_ms)}${d.input_units ? ` · ${str(d.input_units)} in, ${str(d.output_units)} out` : ""}`,
      };
      case "agent_step": return {
        title: event.name === "finish" ? "Model says it's done" : `Model asks for ${event.name}`,
        note: `Step ${str(d.step)}`,
        thought: str(d.thought),
      };
      case "state_change": return { title: str(d.to), note: d.from ? `from ${str(d.from)}` : "new session" };
      case "approval": return { title: `You approved ${APPROVAL_NAMES[event.name] ?? event.name}`, note: d.version ? `version ${str(d.version)}` : "" };
      case "fallback": return { title: "Fixed pipeline takes over", note: str(d.reason) };
      default: return { title: event.name, note: event.kind };
    }
  }

  // ---- drawing -----------------------------------------------------------------------------

  function runBlock(event: AgentEvent): HTMLElement {
    let block = timeline.querySelector<HTMLElement>(`[data-run="${event.run_id}"]`);
    if (block) return block;
    timeline.querySelector(".empty")?.remove();
    block = el("section", "run");
    block.dataset.run = event.run_id;
    block.dataset.start = String(event.ts_ms);
    const head = el("div", "run-head");
    head.append(el("h3", "", event.kind === "run_start" ? event.name : "Step"), el("span", "badge", "running"), el("span", "meta"));
    block.append(head);
    timeline.append(block);
    return block;
  }

  function draw(event: AgentEvent): void {
    const block = runBlock(event);
    const head = block.querySelector(".run-head")!;
    if (event.kind === "run_start") head.querySelector("h3")!.textContent = event.name;
    if (event.kind === "run_end") {
      const badge = head.querySelector(".badge")!;
      badge.textContent = str(event.status);
      badge.className = `badge ${str(event.status)}`;
      head.querySelector(".meta")!.textContent = describe(event).note;
    }
    if (event.kind === "model_call" || event.kind === "agent_step") {
      if (!head.querySelector(".badge.agent")) head.insertBefore(el("span", "badge agent", "agent loop"), head.querySelector(".meta"));
    }
    const row = el("div", "row");
    const offset = (event.ts_ms - Number(block.dataset.start)) / 1000;
    row.append(el("span", "t", `+${offset.toFixed(2)}s`));
    const chip = el("button", `chip lane-${event.lane} k-${event.kind}`);
    chip.type = "button";
    const text = describe(event);
    chip.append(el("b", "", text.title));
    if (text.thought) chip.append(el("small", "thought", `"${text.thought}"`));
    if (text.note) chip.append(el("small", "", text.note));
    chip.addEventListener("click", () => showDetail(event, chip));
    row.append(chip);
    block.append(row);
    timeline.scrollTop = timeline.scrollHeight;
    sideEffects(event);
  }

  function sideEffects(event: AgentEvent): void {
    if (event.kind === "state_change" && event.state) { setState(event.state); void refreshTools(); }
    if (event.kind === "approval") addApproval(event);
  }

  function setState(state: string): void {
    $<HTMLElement>("#state-now").textContent = state;
    const path = $<HTMLElement>("#state-path");
    path.replaceChildren();
    const at = STATES.indexOf(state);
    for (const [index, name] of STATES.entries()) {
      const item = el("li", index < at ? "passed" : index === at ? "now" : "", name);
      path.append(item);
    }
    if (at < 0) path.append(el("li", "now", state));
  }

  async function refreshTools(): Promise<void> {
    if (!shown) return;
    const list = $<HTMLElement>("#tools");
    try {
      const tools = await getJson<ToolRow[]>(`/api/v1/internals/tools?session_id=${encodeURIComponent(shown)}`);
      list.replaceChildren();
      for (const tool of tools.sort((a, b) => Number(b.allowed_now) - Number(a.allowed_now) || a.name.localeCompare(b.name))) {
        const item = el("li", tool.allowed_now ? "on" : "", tool.name);
        item.title = `Allowed in: ${tool.allowed_states.join(", ")}`;
        if (tool.writes) item.append(el("span", "tag", "writes"));
        list.append(item);
      }
    } catch { /* the backend may be restarting; the next state change tries again */ }
  }

  function addApproval(event: AgentEvent): void {
    const list = $<HTMLElement>("#approvals");
    list.querySelector(".empty")?.remove();
    const item = el("li");
    item.append(el("b", "", `You approved ${APPROVAL_NAMES[event.name] ?? event.name}`));
    item.append(el("small", "", `${new Date(event.ts_ms).toLocaleTimeString()}${event.detail.version ? ` · ${str(event.detail.version)}` : ""}`));
    list.append(item);
  }

  function showDetail(event: AgentEvent, chip: HTMLElement): void {
    selectedChip?.classList.remove("selected");
    selectedChip = chip;
    chip.classList.add("selected");
    $<HTMLElement>("#detail-title").textContent = describe(event).title;
    const facts = $<HTMLElement>("#detail-facts");
    facts.replaceChildren();
    const rows: [string, string][] = [
      ["Kind", event.kind], ["Lane", event.lane], ["Name", event.name], ["Status", str(event.status)],
      ["State", str(event.state)], ["Duration", ms(event.duration_ms)],
      ["Time", new Date(event.ts_ms).toLocaleTimeString()], ["Run", event.run_id.slice(0, 8)],
    ];
    for (const [label, value] of rows) if (value) facts.append(el("dt", "", label), el("dd", "", value));
    $<HTMLElement>("#detail-json").textContent = JSON.stringify(event.detail, null, 2);
    $<HTMLElement>("#detail").hidden = false;
    layout.classList.add("with-detail");
  }

  $<HTMLButtonElement>("#detail-close").addEventListener("click", () => {
    $<HTMLElement>("#detail").hidden = true;
    layout.classList.remove("with-detail");
    selectedChip?.classList.remove("selected");
  });

  // ---- which session is shown ----------------------------------------------------------------

  function resetView(): void {
    timeline.replaceChildren(el("p", "empty big", "Use the side panel. Each step you take shows up here as it happens."));
    $<HTMLElement>("#approvals").replaceChildren(el("li", "empty", "None yet"));
    $<HTMLElement>("#state-now").textContent = "None yet";
    $<HTMLElement>("#state-path").replaceChildren();
  }

  function showSession(sessionId: string): void {
    shown = sessionId;
    resetView();
    const row = sessions.find((item) => item.session_id === sessionId);
    $<HTMLElement>("#session-title").textContent = row ? `${row.title}${row.retailer ? ` · ${row.retailer.replace("_", " ")}` : ""}` : "New session";
    if (row) setState(row.state);
    for (const event of bySession.get(sessionId) ?? []) draw(event);
    void refreshTools();
  }

  async function loadSessions(): Promise<void> {
    try {
      sessions = await getJson<SessionRow[]>("/api/v1/internals/sessions");
    } catch { return; }
    const current = picker.value;
    picker.replaceChildren(new Option("Follow the newest session", ""));
    for (const row of sessions) picker.append(new Option(`${row.title} · ${row.state.toLowerCase().replaceAll("_", " ")}`, row.session_id));
    picker.value = follow ? "" : current || shown;
  }

  picker.addEventListener("change", () => {
    follow = picker.value === "";
    stopReplay();
    showSession(follow ? sessions[0]?.session_id ?? "" : picker.value);
  });

  // ---- incoming events -------------------------------------------------------------------------

  function accept(event: AgentEvent): void {
    if (seen.has(event.id)) return;
    seen.add(event.id);
    let sessionId = event.session_id ?? runSession.get(event.run_id) ?? null;
    if (!sessionId) { // a run that is creating its session: hold until its id is known
      pendingByRun.set(event.run_id, [...(pendingByRun.get(event.run_id) ?? []), event]);
      return;
    }
    runSession.set(event.run_id, sessionId);
    const held = pendingByRun.get(event.run_id) ?? [];
    pendingByRun.delete(event.run_id);
    const batch = [...held, event];
    for (const item of batch) item.session_id = sessionId;
    bySession.set(sessionId, [...(bySession.get(sessionId) ?? []), ...batch]);
    if (follow && sessionId !== shown && !replaying && event.kind === "run_start") {
      const target = sessionId;
      void loadSessions().then(() => showSession(target)); // a newer session took over
      return;
    }
    if (sessionId === shown && !replaying) for (const item of batch) draw(item);
  }

  function connect(): void {
    const query = pinned ? `?session_id=${encodeURIComponent(pinned)}` : "";
    const source = new EventSource(`${api}/api/v1/internals/stream${query}`);
    source.addEventListener("agent", (message) => accept(JSON.parse((message as MessageEvent).data) as AgentEvent));
    source.addEventListener("ready", () => {
      connection.textContent = "Live"; connection.className = "pill live";
      void loadSessions().then(() => { if (!shown && sessions[0]) showSession(sessions[0].session_id); });
    });
    source.onerror = () => {
      connection.textContent = "Backend not reachable, retrying"; connection.className = "pill";
    };
  }

  // ---- replay ----------------------------------------------------------------------------------

  function stopReplay(): void {
    window.clearTimeout(replayTimer);
    replaying = false;
    $<HTMLButtonElement>("#live").hidden = true;
    connection.textContent = "Live"; connection.className = "pill live";
  }

  $<HTMLButtonElement>("#replay").addEventListener("click", async () => {
    if (!shown) return;
    stopReplay();
    let events: AgentEvent[];
    try {
      events = await getJson<AgentEvent[]>(`/api/v1/internals/events?session_id=${encodeURIComponent(shown)}`);
    } catch { return; }
    replaying = true;
    resetView();
    connection.textContent = "Replay"; connection.className = "pill replay";
    $<HTMLButtonElement>("#live").hidden = false;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let index = 0;
    const next = (): void => {
      if (!replaying || index >= events.length) { if (replaying) stopReplay(); return; }
      const event = events[index++];
      draw(event);
      const gap = index < events.length ? events[index].ts_ms - event.ts_ms : 0;
      // Real gaps, squeezed: quick steps stay quick, long waits shrink to under a second.
      replayTimer = window.setTimeout(next, reduced ? 0 : Math.min(900, Math.max(180, gap)));
    };
    next();
  });

  $<HTMLButtonElement>("#live").addEventListener("click", () => { stopReplay(); showSession(shown); });

  connect();
})();
