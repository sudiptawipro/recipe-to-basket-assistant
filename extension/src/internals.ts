// Under the hood: a live view of what the backend does for each step in the side panel.
// It reads the masked event stream; it can't change anything.
//
// The flow view groups each button press (a run) into beats. A beat is one thing that
// happened, drawn left to right as who asked, what the harness checked, which tool ran, and
// what the shop was asked: "the agent asks, the harness checks, the tool runs".
(() => {
  type Lane = "user" | "api" | "harness" | "model" | "retailer";
  type AgentEvent = {
    id: string; run_id: string; session_id: string | null; seq: number; ts_ms: number;
    kind: string; lane: Lane; name: string; status: string | null; state: string | null;
    duration_ms: number | null; detail: Record<string, unknown>;
  };
  type SessionRow = { session_id: string; title: string; state: string; retailer: string | null; runs: number };
  type ToolRow = { name: string; allowed_now: boolean; allowed_states: string[]; writes: boolean; agent_may_pick?: boolean };

  const api = "http://127.0.0.1:8000";

  // Friendly names, with the code name kept beside them for people who read the code.
  const STATE_NAMES: Record<string, string> = {
    REQUEST_RECEIVED: "Request received",
    RECIPE_READY: "Recipe ready",
    INGREDIENTS_AWAITING_CONFIRMATION: "Waiting for you to check the ingredients",
    INGREDIENTS_CONFIRMED: "Ingredients confirmed",
    PANTRY_CHECKED: "Pantry checked",
    RETAILER_SELECTED: "Shop chosen",
    PRODUCTS_AWAITING_CONFIRMATION: "Waiting for you to pick products",
    PRODUCTS_CONFIRMED: "Products approved",
    CART_UPDATED: "Swiggy cart updated",
    CART_VERIFIED: "Cart read back and checked",
    AWAITING_ORDER_APPROVAL: "Waiting for you to approve the order",
    AWAITING_APP_ORDER: "Waiting for you to place it in the Swiggy app",
    ORDER_SUBMITTED: "Order sent to Swiggy",
    ORDER_CONFIRMED: "Order confirmed",
    FAILED: "Stopped by an error",
    CANCELLED: "Cancelled",
  };
  const BEFORE_ORDER: [string, string[]][] = [
    ["Dish", ["REQUEST_RECEIVED", "RECIPE_READY"]],
    ["Recipe", ["INGREDIENTS_AWAITING_CONFIRMATION", "INGREDIENTS_CONFIRMED"]],
    ["Pantry", ["PANTRY_CHECKED"]],
    ["Products", ["RETAILER_SELECTED", "PRODUCTS_AWAITING_CONFIRMATION"]],
    ["Review", ["PRODUCTS_CONFIRMED", "CART_UPDATED", "CART_VERIFIED"]],
  ];
  // The Order stage follows the path you took: pay here, or finish in the Swiggy app.
  const PAY_HERE = ["AWAITING_ORDER_APPROVAL", "ORDER_SUBMITTED", "ORDER_CONFIRMED"];
  const IN_APP = ["AWAITING_APP_ORDER", "ORDER_CONFIRMED"];
  const inApp = (): boolean => currentState === "AWAITING_APP_ORDER" || (reached.has("AWAITING_APP_ORDER") && !reached.has("ORDER_SUBMITTED") && !reached.has("AWAITING_ORDER_APPROVAL"));
  const journey = (): [string, string[]][] => [...BEFORE_ORDER, ["Order", inApp() ? IN_APP : PAY_HERE]];
  const GATES: Record<string, string> = { INGREDIENTS_CONFIRMED: "ingredients_confirmed", PRODUCTS_CONFIRMED: "cart_update_approved", ORDER_SUBMITTED: "order_approved", AWAITING_APP_ORDER: "handed_to_retailer_app" };
  const TOOL_NAMES: Record<string, [string, string | null]> = {
    calculate_missing_ingredients: ["Work out what to buy", null],
    get_pantry: ["Read your pantry", null],
    calculate_basket_cost: ["Work out packs and cost", null],
    scale_recipe: ["Scale the recipe", null],
    normalise_ingredients: ["Tidy ingredient names", null],
    retailer_search_products: ["Search Swiggy products", "search_products"],
    retailer_prepare_cart: ["Preview the cart", "get_cart"],
    retailer_add_to_cart: ["Update your Swiggy cart", "update_cart, then get_cart"],
    retailer_get_cart: ["Read your Swiggy cart", "get_cart"],
    retailer_get_payment_options: ["Get payment options", "get_payment_options"],
    retailer_checkout: ["Place the order", "get_orders, then checkout"],
    retailer_get_order_status: ["Look up the order", "get_orders"],
    retailer_check_payment: ["Check the payment", "check_payment_status"],
    retailer_note_open_orders: ["Note your open orders", "get_orders"],
    retailer_find_app_order: ["Look for the order you placed in the app", "get_orders"],
    finish: ["Hand back the picks", null],
  };
  // Why the backend's own step code calls each tool (the AI model doesn't choose these).
  const TOOL_WHY: Record<string, string> = {
    calculate_missing_ingredients: "to work out what to buy after your pantry answers",
    calculate_basket_cost: "to work out how many packs you need and what they cost",
    get_pantry: "to read the staples you keep and what you have for this recipe",
    scale_recipe: "to fit the recipe to your servings",
    normalise_ingredients: "to tidy ingredient names before searching",
    retailer_search_products: "to find products for what you need",
    retailer_prepare_cart: "to price your picks without changing your cart",
    retailer_add_to_cart: "to put the products you approved in your Swiggy cart",
    retailer_get_cart: "to read your Swiggy cart back and check it",
    retailer_get_payment_options: "to list the ways Swiggy lets you pay",
    retailer_checkout: "to place the order you approved",
    retailer_get_order_status: "to find out what happened to a sent order",
    retailer_check_payment: "to see whether your UPI payment went through",
    retailer_note_open_orders: "to remember your open orders, so a new one can be spotted",
    retailer_find_app_order: "to look for the order you placed in the Swiggy app (read only)",
  };
  const APPROVAL_NAMES: Record<string, string> = {
    ingredients_confirmed: "the ingredients",
    cart_update_approved: "the cart update",
    order_approved: "the order",
    handed_to_retailer_app: "finishing in the Swiggy app",
    disconnected_retailer: "signing out of Swiggy",
    placed_in_retailer_app: "placing the order in the Swiggy app",
  };

  const $ = <T extends HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;
  const timeline = $<HTMLElement>("#timeline");
  const logView = $<HTMLElement>("#log");
  const picker = $<HTMLSelectElement>("#session-pick");
  const connection = $<HTMLElement>("#connection");
  const layout = $<HTMLElement>(".layout");

  const pinned = new URLSearchParams(location.search).get("session") ?? "";
  let follow = !pinned;
  let shown = pinned;
  let replaying = false;
  let paused = false;
  let replayTimer = 0;
  let replayQueue: AgentEvent[] = [];
  let currentState = "";
  const reached = new Map<string, number>(); // state -> when it was reached
  const approvals = new Map<string, AgentEvent>();
  const bySession = new Map<string, AgentEvent[]>();
  const pendingByRun = new Map<string, AgentEvent[]>(); // events sent before their session existed
  const runSession = new Map<string, string>();
  const seen = new Set<string>();
  const drawnRuns = new Map<string, AgentEvent[]>(); // events shown so far, per run
  const openRuns = new Set<string>();
  let latestRun = "";
  let sessions: SessionRow[] = [];
  let selected: HTMLElement | null = null;
  let view: "flow" | "log" = "flow";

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
  const ms = (value: number | null | undefined): string => (value === null || value === undefined ? "" : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`);
  const clock = (ts: number): string => new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const stamp = (ts: number): string => `${new Date(ts).toLocaleDateString([], { day: "numeric", month: "short" })}, ${clock(ts)}`;
  const stateName = (state: string): string => (state === "ORDER_CONFIRMED" && inApp() ? "Order placed in the Swiggy app" : STATE_NAMES[state] ?? state);
  const toolName = (name: string): string => TOOL_NAMES[name]?.[0] ?? name.replaceAll("_", " ");

  // ---- the journey rail, from the states reached --------------------------------------------

  function renderJourney(): void {
    const list = $<HTMLElement>("#journey");
    list.replaceChildren();
    const JOURNEY = journey();
    const ORDER = JOURNEY.flatMap(([, states]) => states);
    const at = ORDER.indexOf(currentState);
    for (const [tab, states] of JOURNEY) {
      const indices = states.map((s) => ORDER.indexOf(s));
      const status = at < 0 ? "todo" : Math.max(...indices) < at ? "done" : indices.includes(at) ? "now" : "todo";
      const item = el("li", `stage ${status}`);
      const head = el("div", "stage-head");
      const mark = el("span", "mark");
      if (status === "done") mark.append(iconSvg("check", 14));
      head.append(mark, el("b", undefined, tab), el("small", undefined, status === "done" ? "done" : status === "now" ? "you are here" : "to come"));
      item.append(head);
      const sub = el("ol", "substates");
      for (const state of states) {
        const index = ORDER.indexOf(state);
        const subStatus = at < 0 ? "todo" : index < at ? "done" : index === at ? "now" : "todo";
        const row = el("li", subStatus);
        row.append(el("span", "dot"), el("span", "sname", stateName(state)));
        const when = reached.get(state);
        row.append(el("small", "when", when ? clock(when) : subStatus === "todo" ? "pending" : ""));
        row.title = state;
        sub.append(row);
        const gate = GATES[state];
        if (gate) {
          const gateRow = el("li", `gate ${approvals.has(gate) ? "done" : "todo"}`);
          gateRow.append(el("span", "dot"), el("span", "sname", approvals.has(gate) ? `You approved ${APPROVAL_NAMES[gate]}` : `Needs your approval: ${APPROVAL_NAMES[gate]}`));
          const ev = approvals.get(gate);
          gateRow.append(el("small", "when", ev ? clock(ev.ts_ms) : "pending"));
          sub.insertBefore(gateRow, row);
        }
      }
      item.append(sub);
      list.append(item);
    }
    if (currentState === "FAILED" || currentState === "CANCELLED") list.append(el("li", "stage failed", stateName(currentState)));
  }

  async function refreshTools(): Promise<void> {
    if (!shown) return;
    const list = $<HTMLElement>("#tools");
    try {
      const tools = await getJson<ToolRow[]>(`/api/v1/internals/tools?session_id=${encodeURIComponent(shown)}`);
      list.replaceChildren();
      for (const tool of tools.sort((a, b) => Number(b.allowed_now) - Number(a.allowed_now) || a.name.localeCompare(b.name))) {
        const item = el("li", tool.allowed_now ? "on" : "");
        const text = el("span", "tname"); text.append(el("b", undefined, toolName(tool.name)), el("code", undefined, tool.name));
        item.append(text);
        item.title = `Allowed in: ${tool.allowed_states.map(stateName).join(", ")}`;
        if (tool.writes) item.append(el("span", "tag", "Changes Swiggy"));
        else if (tool.agent_may_pick) item.append(el("span", "tag agent", "Agent may pick"));
        list.append(item);
      }
    } catch { /* the backend may be restarting; the next state change tries again */ }
  }

  function renderApprovals(): void {
    const list = $<HTMLElement>("#approvals");
    list.replaceChildren();
    if (approvals.size === 0) { list.append(el("li", "empty", "None yet")); return; }
    for (const event of approvals.values()) {
      const item = el("li");
      item.append(el("b", "", `You approved ${APPROVAL_NAMES[event.name] ?? event.name}`));
      item.append(el("small", "", `${stamp(event.ts_ms)}${event.detail.version ? ` · version ${str(event.detail.version)}` : ""}`));
      list.append(item);
    }
  }

  // ---- runs, beats and nodes -------------------------------------------------------------------

  type Node = { lane: Lane | "local"; title: string; note?: string; code?: string; status?: "ok" | "bad" | "wait" | "info"; event?: AgentEvent };
  type Beat = { kind: "chain" | "ribbon"; ts: number; nodes: Node[]; tone?: string };

  function harnessNode(start: AgentEvent | undefined, refused: AgentEvent | undefined): Node {
    if (refused) return { lane: "harness", title: "Refused", note: str(refused.detail.rule), status: "bad", event: refused };
    const state = start?.state ? stateName(start.state) : "";
    return { lane: "harness", title: "Checks pass", note: `allowed in "${state}" · call ${str(start?.detail.call)} of ${str(start?.detail.budget)} · arguments fit · timeout set`, status: "ok", event: start };
  }

  // A failed try the harness repeats: a read that timed out. A write is never repeated.
  const retrying = (end: AgentEvent | undefined): boolean => !!end && end.status === "failed" && /^Read-only, safe to repeat/.test(str(end.detail.retry));
  function retryNode(ends: AgentEvent[]): Node | null {
    const first = ends.find((e) => e.status === "failed" && e.detail.retry);
    if (!first) return null;
    const again = retrying(first);
    return { lane: "harness", title: again ? "Timed out, tried again" : "Timed out, not retried", note: str(first.detail.retry), status: again ? "wait" : "bad", event: first };
  }

  function toolNodes(name: string, start: AgentEvent | undefined, end: AgentEvent | undefined): Node[] {
    const nodes: Node[] = [];
    const [label, mcp] = TOOL_NAMES[name] ?? [toolName(name), null];
    nodes.push({ lane: name.startsWith("retailer_") ? "retailer" : "local", title: label, code: name, status: end ? (end.status === "succeeded" ? "ok" : "bad") : "wait", note: end ? `${str(end.status)} · ${ms(end.duration_ms)}` : "running…", event: end ?? start });
    if (mcp) nodes[0].note = `${nodes[0].note} · Swiggy MCP: ${mcp}`;
    return nodes;
  }

  // Groups a run's events into beats. Pure: the same events always draw the same flow.
  function beats(events: AgentEvent[]): Beat[] {
    const out: Beat[] = [];
    const sorted = [...events].sort((a, b) => a.seq - b.seq);
    let i = 0;
    while (i < sorted.length) {
      const e = sorted[i];
      if (e.kind === "run_start" || e.kind === "run_end") { i++; continue; }
      if (e.kind === "state_change") {
        out.push({ kind: "ribbon", ts: e.ts_ms, tone: "state", nodes: [{ lane: "api", title: `State: ${stateName(str(e.detail.to) || str(e.state))}`, note: e.detail.from ? `from ${stateName(str(e.detail.from))}` : "new session", code: str(e.detail.to) || str(e.state), event: e }] });
        i++; continue;
      }
      if (e.kind === "approval") {
        out.push({ kind: "ribbon", ts: e.ts_ms, tone: "approval", nodes: [{ lane: "user", title: `You approved ${APPROVAL_NAMES[e.name] ?? e.name}`, note: e.detail.version ? `bound to version ${str(e.detail.version)}` : "", status: "ok", event: e }] });
        i++; continue;
      }
      if (e.kind === "tool_list") {
        const offered = (e.detail.offered as string[] | undefined) ?? [];
        const writes = (e.detail.writes_kept as string[] | undefined) ?? [];
        out.push({ kind: "ribbon", ts: e.ts_ms, tone: "tools", nodes: [{ lane: "harness", title: `Harness gives the agent ${offered.length} read-only tool${offered.length === 1 ? "" : "s"}, at most ${str(e.detail.max_steps)} steps`, note: `${offered.join(", ")} · kept from it: ${writes.join(", ")} and every other write`, event: e }] });
        i++; continue;
      }
      if (e.kind === "fallback") {
        out.push({ kind: "ribbon", ts: e.ts_ms, tone: "fallback", nodes: [{ lane: "api", title: "Fixed code takes over", note: str(e.detail.reason), event: e }] });
        i++; continue;
      }
      if (e.kind === "model_call" && !/^agent step/.test(e.name)) {
        out.push({ kind: "chain", ts: e.ts_ms, nodes: [
          { lane: "api", title: "Backend asks the AI model", note: "the step's code needs the model here" },
          { lane: "model", title: `AI model: ${e.name}`, note: `${str(e.detail.schema)} · ${str(e.status)} · ${ms(e.duration_ms)}`, status: e.status === "failed" ? "bad" : "ok", event: e },
        ] });
        i++; continue;
      }
      if ((e.kind === "model_call" && /^agent step/.test(e.name)) || e.kind === "agent_step") {
        // One agent step: the model's request, the harness check, the tool, its result.
        const step = e.kind === "agent_step" ? str(e.detail.step) : e.name.replace("agent step ", "");
        let model: AgentEvent | undefined; let ask: AgentEvent | undefined; let retries = 0;
        while (i < sorted.length && ((sorted[i].kind === "model_call" && sorted[i].name === `agent step ${step}`) || (sorted[i].kind === "agent_step" && str(sorted[i].detail.step) === step))) {
          if (sorted[i].kind === "model_call") { if (model?.detail.retry) retries++; model = sorted[i]; } else ask = sorted[i];
          i++;
        }
        const nodes: Node[] = [{ lane: "model", title: `AI model, step ${step}${["", " (second try)", " (third try)"][retries] ?? ""}`, note: ask ? `"${str(ask.detail.thought)}"` : model ? `${str(model.status)} · ${ms(model.duration_ms)}` : "", status: model?.status === "failed" || model?.status === "invalid" ? "bad" : "info", event: ask ?? model }];
        if (ask) {
          nodes.push({ lane: "model", title: ask.name === "finish" ? "Says it's done" : `Asks for ${toolName(ask.name)}`, code: ask.name, event: ask });
          let start: AgentEvent | undefined; let end: AgentEvent | undefined; let refused: AgentEvent | undefined;
          const ends: AgentEvent[] = [];
          while (i < sorted.length && sorted[i].name === ask.name && ["tool_start", "tool_end", "tool_refused"].includes(sorted[i].kind)) {
            if (sorted[i].kind === "tool_start") start = start ?? sorted[i];
            else if (sorted[i].kind === "tool_end") { end = sorted[i]; ends.push(sorted[i]); }
            else refused = sorted[i];
            i++;
          }
          if (ask.name === "finish") nodes.push(refused ? harnessNode(undefined, refused) : { lane: "harness", title: "Picks checked", note: "every pick must be a product the search returned", status: "ok" });
          else {
            nodes.push(harnessNode(start, refused));
            const retry = retryNode(ends);
            if (retry) nodes.push(retry);
            if (!refused) nodes.push(...toolNodes(ask.name, start, end));
          }
        }
        out.push({ kind: "chain", ts: e.ts_ms, tone: "agent", nodes });
        continue;
      }
      if (e.kind === "tool_start" || e.kind === "tool_end" || e.kind === "tool_refused") {
        let start: AgentEvent | undefined; let end: AgentEvent | undefined; let refused: AgentEvent | undefined;
        const ends: AgentEvent[] = [];
        const name = e.name;
        while (i < sorted.length && sorted[i].name === name && ["tool_start", "tool_end", "tool_refused"].includes(sorted[i].kind)) {
          if (sorted[i].kind === "tool_start") { if (start && (refused || (end && !retrying(end)))) break; start = start ?? sorted[i]; }
          else if (sorted[i].kind === "tool_end") { end = sorted[i]; ends.push(sorted[i]); }
          else refused = sorted[i];
          i++;
        }
        const nodes: Node[] = [{ lane: "api", title: `Backend calls ${toolName(name)}`, note: TOOL_WHY[name] ?? "this step needs it; the step's code chooses it, not the AI model" }, harnessNode(start, refused)];
        const retry = retryNode(ends);
        if (retry) nodes.push(retry);
        if (!refused) nodes.push(...toolNodes(name, start, end));
        out.push({ kind: "chain", ts: (start ?? end ?? refused ?? e).ts_ms, nodes });
        continue;
      }
      i++;
    }
    return out;
  }

  const LANE_ICON: Record<string, string> = { user: "user", api: "server", harness: "shield", model: "chip", retailer: "store", local: "tool" };

  function nodeEl(node: Node, tone?: string): HTMLElement {
    const box = el("button", `node lane-${node.lane}${node.status ? ` st-${node.status}` : ""}`);
    box.type = "button";
    const icon = node.status === "bad" ? "stop" : tone === "state" ? "flag" : tone === "approval" ? "check" : tone === "fallback" ? "wrench" : LANE_ICON[node.lane] ?? "tool";
    const title = el("b");
    title.append(iconSvg(icon, 15), el("span", undefined, node.title));
    box.append(title);
    if (node.code) box.append(el("code", undefined, node.code));
    if (node.note) box.append(el("small", undefined, node.note));
    if (node.event) box.addEventListener("click", () => showDetail(node.event!, box));
    else box.disabled = true;
    return box;
  }

  function renderRun(runId: string): void {
    const events = drawnRuns.get(runId) ?? [];
    if (events.length === 0) return;
    timeline.querySelector(".empty")?.remove();
    let block = timeline.querySelector<HTMLDetailsElement>(`[data-run="${runId}"]`);
    if (!block) {
      block = el("details", "run");
      block.dataset.run = runId;
      // Only your own clicks keep a step open; the latest step is open by default.
      block.addEventListener("click", (event) => {
        if (!(event.target as HTMLElement).closest("summary")) return;
        if (block!.open) openRuns.delete(runId); else openRuns.add(runId);
      });
      timeline.append(block);
    }
    const start = events.find((e) => e.kind === "run_start");
    const end = events.find((e) => e.kind === "run_end");
    const first = Math.min(...events.map((e) => e.ts_ms));
    const usedAgent = events.some((e) => e.kind === "agent_step" || (e.kind === "model_call" && /^agent step/.test(e.name)));
    const summary = el("summary", "run-head");
    summary.append(el("span", "when", stamp(start?.ts_ms ?? first)));
    summary.append(el("h3", undefined, start?.name ?? "Step"));
    const status = end ? str(end.status) : "running";
    summary.append(el("span", `badge ${status}`, status === "succeeded" ? "done" : status));
    if (usedAgent) summary.append(el("span", "badge agent", "agent loop"));
    if (end) summary.append(el("span", "meta", `${ms(end.duration_ms)} · ${str(end.detail.tool_calls)} tool call${end.detail.tool_calls === 1 ? "" : "s"} · ${str(end.detail.model_calls)} model call${end.detail.model_calls === 1 ? "" : "s"}`));
    const body = el("div", "beats");
    for (const beat of beats(events)) {
      const row = el("div", `beat ${beat.kind}${beat.tone ? ` tone-${beat.tone}` : ""}`);
      row.append(el("span", "t", clock(beat.ts)));
      const chain = el("div", "chain");
      beat.nodes.forEach((node, index) => {
        if (index) chain.append(el("span", "arrow", "→"));
        chain.append(nodeEl(node, beat.tone));
      });
      row.append(chain);
      body.append(row);
    }
    if (!end) body.append(el("p", "running", "Working…"));
    block.replaceChildren(summary, body);
    block.open = openRuns.has(runId) || runId === latestRun;
  }

  function collapseOthers(keep: string): void {
    openRuns.clear();
    timeline.querySelectorAll<HTMLDetailsElement>("details.run").forEach((d) => { d.open = d.dataset.run === keep; });
  }

  function logRow(event: AgentEvent): void {
    const row = el("button", `log-row lane-${event.lane}`);
    row.type = "button";
    row.append(el("span", "t", clock(event.ts_ms)), el("span", "lane", event.lane), el("span", "kind", event.kind), el("span", "name", event.kind === "state_change" ? stateName(str(event.detail.to)) : toolName(event.name)), el("span", "st", str(event.status)));
    row.addEventListener("click", () => showDetail(event, row));
    logView.append(row);
  }

  function draw(event: AgentEvent): void {
    const isNewRun = !drawnRuns.has(event.run_id);
    drawnRuns.set(event.run_id, [...(drawnRuns.get(event.run_id) ?? []), event]);
    if (isNewRun) {
      const previous = latestRun;
      latestRun = event.run_id;
      // The last step closes as the next starts, unless you opened it yourself.
      if (replaying) collapseOthers(event.run_id);
      else if (previous && !openRuns.has(previous)) {
        const old = timeline.querySelector<HTMLDetailsElement>(`[data-run="${previous}"]`);
        if (old) old.open = false;
      }
    }
    if (event.kind === "state_change") {
      const to = str(event.detail.to) || str(event.state);
      if (to) { currentState = to; if (!reached.has(to)) reached.set(to, event.ts_ms); renderJourney(); void refreshTools(); }
    }
    if (event.kind === "approval") { approvals.set(event.name, event); renderApprovals(); renderJourney(); }
    renderRun(event.run_id);
    logRow(event);
    $<HTMLElement>("#run-count").textContent = `${drawnRuns.size} step${drawnRuns.size === 1 ? "" : "s"} so far`;
    const target = view === "flow" ? timeline : logView;
    target.scrollTop = target.scrollHeight;
  }

  function showDetail(event: AgentEvent, node: HTMLElement): void {
    selected?.classList.remove("selected");
    selected = node;
    node.classList.add("selected");
    $<HTMLElement>("#detail-title").textContent = event.kind === "state_change" ? stateName(str(event.detail.to)) : toolName(event.name);
    const facts = $<HTMLElement>("#detail-facts");
    facts.replaceChildren();
    const rows: [string, string][] = [
      ["What", event.kind.replaceAll("_", " ")], ["Who", event.lane], ["Code name", event.name], ["Status", str(event.status)],
      ["State", event.state ? `${stateName(event.state)} (${event.state})` : ""], ["Took", ms(event.duration_ms)],
      ["When", stamp(event.ts_ms)], ["Run", event.run_id.slice(0, 8)],
    ];
    for (const [label, value] of rows) if (value) facts.append(el("dt", "", label), el("dd", "", value));
    $<HTMLElement>("#detail-json").textContent = JSON.stringify(event.detail, null, 2);
    $<HTMLElement>("#detail").hidden = false;
    layout.classList.add("with-detail");
  }

  $<HTMLButtonElement>("#detail-close").addEventListener("click", () => {
    $<HTMLElement>("#detail").hidden = true;
    layout.classList.remove("with-detail");
    selected?.classList.remove("selected");
  });

  $<HTMLButtonElement>("#expand-all").addEventListener("click", () => {
    timeline.querySelectorAll<HTMLDetailsElement>("details.run").forEach((d) => { d.open = true; openRuns.add(d.dataset.run!); });
  });
  $<HTMLButtonElement>("#collapse-all").addEventListener("click", () => collapseOthers(latestRun));

  function setView(next: "flow" | "log"): void {
    view = next;
    timeline.hidden = next !== "flow";
    logView.hidden = next !== "log";
    $<HTMLElement>(".timeline-tools").classList.toggle("log-mode", next === "log");
    for (const [id, value] of [["#view-flow", "flow"], ["#view-log", "log"]] as const) {
      $<HTMLButtonElement>(id).classList.toggle("on", value === next);
      $<HTMLButtonElement>(id).setAttribute("aria-pressed", String(value === next));
    }
  }
  $<HTMLButtonElement>("#view-flow").addEventListener("click", () => setView("flow"));
  $<HTMLButtonElement>("#view-log").addEventListener("click", () => setView("log"));

  // ---- which session is shown ----------------------------------------------------------------

  function resetView(): void {
    timeline.replaceChildren(el("p", "empty big", "Use the side panel. Each step you take shows up here as it happens."));
    logView.replaceChildren();
    drawnRuns.clear(); openRuns.clear(); reached.clear(); approvals.clear();
    latestRun = ""; currentState = "";
    renderApprovals();
    renderJourney();
    $<HTMLElement>("#run-count").textContent = "";
  }

  function showSession(sessionId: string): void {
    shown = sessionId;
    resetView();
    const row = sessions.find((item) => item.session_id === sessionId);
    $<HTMLElement>("#session-title").textContent = row ? `${row.title}${row.retailer ? ` · ${row.retailer.replace("_", " ")}` : ""}` : "New session";
    if (row) { currentState = row.state; renderJourney(); }
    for (const event of bySession.get(sessionId) ?? []) draw(event);
    void refreshTools();
  }

  async function loadSessions(): Promise<void> {
    try {
      sessions = await getJson<SessionRow[]>("/api/v1/internals/sessions");
    } catch { return; }
    const current = picker.value;
    picker.replaceChildren(new Option("Follow the newest session", ""));
    for (const row of sessions) picker.append(new Option(`${row.title} · ${stateName(row.state).toLocaleLowerCase()}`, row.session_id));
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
    const sessionId = event.session_id ?? runSession.get(event.run_id) ?? null;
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
      if (!replaying) { connection.textContent = "Live"; connection.className = "pill live"; }
      void loadSessions().then(() => { if (!shown && sessions[0]) showSession(sessions[0].session_id); });
    });
    source.onerror = () => {
      connection.textContent = "Backend not reachable, retrying"; connection.className = "pill";
    };
  }

  // ---- replay ----------------------------------------------------------------------------------

  function replayControls(on: boolean): void {
    for (const id of ["#pause", "#step", "#speed", "#live"]) $<HTMLElement>(id).hidden = !on;
    $<HTMLButtonElement>("#pause").textContent = "Pause";
  }

  function stopReplay(): void {
    window.clearTimeout(replayTimer);
    replaying = false; paused = false; replayQueue = [];
    replayControls(false);
    connection.textContent = "Live"; connection.className = "pill live";
  }

  function nextReplayEvent(): void {
    if (!replaying) return;
    const event = replayQueue.shift();
    if (!event) { connection.textContent = "Replay finished"; return; }
    draw(event);
    if (paused) return;
    const gap = replayQueue.length ? replayQueue[0].ts_ms - event.ts_ms : 0;
    const speed = Number($<HTMLSelectElement>("#speed").value) || 1;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    // Real gaps, squeezed: quick steps stay quick, long waits shrink to about a second.
    replayTimer = window.setTimeout(nextReplayEvent, reduced ? 0 : Math.min(1400, Math.max(300, gap)) / speed);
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
    replayQueue = events;
    connection.textContent = "Replay"; connection.className = "pill replay";
    replayControls(true);
    nextReplayEvent();
  });

  $<HTMLButtonElement>("#pause").addEventListener("click", () => {
    paused = !paused;
    $<HTMLButtonElement>("#pause").textContent = paused ? "Resume" : "Pause";
    if (paused) window.clearTimeout(replayTimer); else nextReplayEvent();
  });
  $<HTMLButtonElement>("#step").addEventListener("click", () => {
    if (!paused) { paused = true; window.clearTimeout(replayTimer); $<HTMLButtonElement>("#pause").textContent = "Resume"; }
    nextReplayEvent();
  });
  $<HTMLButtonElement>("#live").addEventListener("click", () => { stopReplay(); showSession(shown); });

  for (const [cls, icon] of [["who-user", "user"], ["who-api", "server"], ["who-harness", "shield"], ["who-model", "chip"], ["who-retailer", "store"]]) {
    document.querySelector(`.${cls}`)?.prepend(iconSvg(icon, 15));
  }
  // Press an actor in the legend to show only its steps; press it again to show all.
  let filter = "";
  function setFilter(lane: string): void {
    filter = filter === lane ? "" : lane;
    for (const target of [timeline, logView]) {
      if (filter) target.dataset.filter = filter; else delete target.dataset.filter;
    }
    document.querySelectorAll<HTMLButtonElement>(".legend button.who").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lane === filter)));
    $<HTMLElement>("#filter-note").hidden = !filter;
  }
  document.querySelectorAll<HTMLButtonElement>(".legend button.who").forEach((b) => b.addEventListener("click", () => setFilter(b.dataset.lane!)));

  // The side panel says when you start a new basket. Following the newest session, this
  // view clears and waits for your first step; the old basket stays in the session list.
  try {
    const channel = new BroadcastChannel("r2b");
    channel.addEventListener("message", (message: MessageEvent) => {
      if ((message.data as { type?: string } | null)?.type !== "new-basket" || !follow || replaying) return;
      shown = "";
      resetView();
      timeline.replaceChildren(el("p", "empty big", "New basket, waiting for your first step."));
      $<HTMLElement>("#session-title").textContent = "New basket";
      void loadSessions();
    });
  } catch { /* no BroadcastChannel: the view switches when the new basket's first step runs */ }

  renderJourney();
  connect();
})();
