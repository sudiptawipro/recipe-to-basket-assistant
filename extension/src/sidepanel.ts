type Ingredient = { name: string; quantity: string | number | null; unit: string | null; optional: boolean; preparation_note: string | null; source_text: string | null };
type Recipe = { title: string; servings: number; ingredients: Ingredient[]; instructions: string[]; source_url?: string | null; image_url?: string | null; page_servings?: number | null; servings_note?: string | null };
type Session = { session_id: string; state: string; recipe: Recipe };
type Missing = { name: string; required_quantity: string | null; pantry_quantity_used: string; missing_quantity: string | null; unit: string | null; uncertain: boolean };
type PantryItem = { id: number; name: string; quantity: string; unit: string | null };
type Candidate = { retailer: string; retailer_product_id: string; retailer_variant_id?: string | null; ingredient_name: string; display_name: string; brand: string | null; pack_quantity: string; pack_unit: string; available: boolean; confidence: string; reason: string; unit_price: string; recommended_quantity?: number | null; estimated_total?: string | null; image_url?: string | null };
type ProductResults = { ingredient_name: string; missing_quantity: string; unit: string; candidates: Candidate[]; pick_product_id?: string | null; pick_quantity?: number | null; pick_reason?: string | null; best_value_product_id?: string | null; best_value_quantity?: number | null; best_value_note?: string | null; not_available?: boolean; hidden?: number; query?: string | null };
type Cart = {
  retailer: string; items: { product: Candidate; quantity: number; line_total: string; note?: string | null }[]; payable_amount: string; cart_version: string;
  live?: boolean; estimated?: boolean; bill_lines?: { label: string; value: string }[]; notices?: string[]; replaces?: string[]; address_id?: string | null; address_label?: string | null; address_mismatch?: boolean;
};
type PaymentOption = { key: string; label: string; method: string; intent_app: string | null; qr: boolean; note: string | null };
type PendingPayment = { paas_id: string; transaction_id: string | null; upi_intent_url: string | null; bridge_url: string | null; is_qr: boolean; poll_interval_seconds: number; max_poll_seconds: number };
type Order = { order_id: string; status: string; retailer: string; delivery_status: string; payment?: PendingPayment | null; message?: string | null };
type Handoff = { retailer: string; cart: Cart; handed_at: string; message: string };
type HandoffCheck = { found: boolean; order: Order | null; message: string };
type PaymentStatus = { order_id: string; status: string; terminal: boolean; message: string | null };
type ProductChoice = { retailer_product_id: string; quantity: number; why: "agent" | "value" | "you" };

const api = "http://127.0.0.1:8000";
const $ = <T extends HTMLElement = HTMLElement>(selector: string): T => document.querySelector<T>(selector)!;
const form = $<HTMLFormElement>("#start-form");
const statusMessage = $("#status");
let sessionId = "";
let currentRecipe: Recipe | null = null;
let recipeIngredients: Ingredient[] = [];
let cartSelections: { retailer_product_id: string; quantity: number }[] = [];
let currentCart: Cart | null = null;
let productGroups: ProductResults[] = [];
let activeProductIndex = 0;
const selectedProducts = new Map<number, ProductChoice>();

// ---- Steps: six tabs. You can go back to any step you have reached; a step whose
// decision is already recorded on the server opens read-only, because the workflow only
// moves forward.
const steps = ["start-form", "recipe-card", "pantry-card", "shopping-card", "review-card", "order-card"];
const ORDER_STEP = 5;
const ADDRESS_FIRST = "Fix the delivery address on Review first";
let furthestStep = 0;
const lockedSteps = new Set<number>();

function setProgress(index: number): void {
  const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>("#progress button"));
  buttons.forEach((button, i) => {
    button.parentElement!.classList.toggle("done", i < furthestStep || lockedSteps.has(i));
    button.parentElement!.classList.toggle("current", i === index);
    // The Order tab follows the same rule as "Continue to the order".
    const blocked = i === ORDER_STEP && Boolean(currentCart?.address_mismatch);
    button.disabled = i > furthestStep || blocked;
    button.title = blocked ? ADDRESS_FIRST : "";
    if (i === index) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current");
  });
}

function showStepIndex(index: number): void {
  furthestStep = Math.max(furthestStep, index);
  steps.forEach((id, i) => { $(`#${id}`).hidden = i !== index; });
  const card = $(`#${steps[index]}`);
  card.scrollTop = 0;
  applyLock(index);
  setProgress(index);
}

function showStep(step: HTMLElement): void { showStepIndex(Math.max(0, steps.indexOf(step.id))); }

function lockStep(index: number): void { lockedSteps.add(index); }

function applyLock(index: number): void {
  const card = $(`#${steps[index]}`);
  const locked = lockedSteps.has(index);
  card.classList.toggle("locked", locked);
  card.querySelector(".lock-note")?.remove();
  if (!locked) return;
  for (const control of Array.from(card.querySelectorAll<HTMLInputElement | HTMLButtonElement | HTMLTextAreaElement | HTMLSelectElement>("input, button, textarea, select"))) {
    if (!control.closest(".keep-live")) control.disabled = true;
  }
  const note = paragraph("You already confirmed this step. ", "lock-note keep-live");
  const target = REWIND_FOR_STEP[index];
  if (target && !lockedSteps.has(5)) {
    const change = el("button", "link-button", "Change this step"); change.type = "button";
    change.addEventListener("click", () => { void changeStep(index, target); });
    note.append(change, document.createTextNode(" · "));
  }
  const restart = el("button", "link-button", "Start a new basket"); restart.type = "button";
  restart.addEventListener("click", () => { if (window.confirm("Start a new basket? This one stays as it is on Swiggy.")) startNewBasket(); });
  note.append(restart);
  (card.querySelector(".step-head") ?? card.firstElementChild)?.after(note);
}

// A new basket starts the panel over; Under the hood clears too and keeps the old one listed.
function startNewBasket(): void {
  try { const channel = new BroadcastChannel("r2b"); channel.postMessage({ type: "new-basket" }); channel.close(); } catch { /* older browsers */ }
  window.location.reload();
}

// Steps you can reopen, and what the server resets. The order can't be reopened once sent.
const REWIND_FOR_STEP: Record<number, "recipe" | "pantry" | "products"> = { 1: "recipe", 2: "pantry", 3: "products", 4: "products" };
const REWIND_WARNING: Record<string, string> = {
  recipe: "Change the recipe? Your pantry answers, product picks and cart review are cleared, and each needs your approval again. Your Swiggy cart only changes when you approve a new cart.",
  pantry: "Change the pantry check? Your product picks and cart review are cleared, and each needs your approval again. Your Swiggy cart only changes when you approve a new cart.",
  products: "Change your product picks? The cart review and order approval are cleared. Your Swiggy cart only changes when you approve the new cart.",
};

function unlockFrom(index: number): void {
  for (let i = index; i < steps.length; i++) {
    lockedSteps.delete(i);
    const card = $(`#${steps[i]}`);
    card.classList.remove("locked");
    card.querySelector(".lock-note")?.remove();
    card.querySelectorAll<HTMLInputElement | HTMLButtonElement | HTMLTextAreaElement | HTMLSelectElement>("input, button, textarea, select").forEach((control) => { control.disabled = false; });
  }
  furthestStep = index;
}

async function changeStep(stepIndex: number, target: "recipe" | "pantry" | "products"): Promise<void> {
  if (!window.confirm(REWIND_WARNING[target])) return;
  try {
    await apiRequest<Session>(`/api/v1/sessions/${sessionId}/rewind`, jsonBody({ to: target }));
  } catch (error) { showError($(`#${steps[stepIndex]}`).querySelector(".lock-note") as HTMLElement ?? $("#status"), error, "Could not reopen that step."); return; }
  currentCart = null; cartSelections = [];
  $("#cart-preview").hidden = true; $("#verified-cart").hidden = true; $("#to-order").hidden = true;
  $<HTMLButtonElement>("#approve-cart").hidden = true;
  $<HTMLSelectElement>("#payment-method").replaceChildren();
  $<HTMLInputElement>("#order-approval").checked = false;
  $("#order-status").replaceChildren();
  resetHandoff();
  if (target === "recipe") {
    unlockFrom(1);
    productGroups = []; selectedProducts.clear(); $("#product-area").hidden = true; $("#pantry-summary").hidden = true;
    if (currentRecipe) showRecipe(currentRecipe); else showStepIndex(1);
  } else if (target === "pantry") {
    unlockFrom(2);
    productGroups = []; selectedProducts.clear(); $("#product-area").hidden = true; $("#pantry-summary").hidden = true;
    showStepIndex(2);
    await refreshPantry();
  } else {
    unlockFrom(3);
    showStepIndex(3);
    renderProductGroup();
  }
  setProgress(steps.indexOf(target === "recipe" ? "recipe-card" : target === "pantry" ? "pantry-card" : "shopping-card"));
}

for (const button of Array.from(document.querySelectorAll<HTMLButtonElement>("#progress button"))) {
  button.addEventListener("click", () => {
    const index = Number(button.dataset.step);
    // Opening Order from its tab loads the same details as "Continue to the order".
    if (index === ORDER_STEP && currentCart && !lockedSteps.has(ORDER_STEP)) void showOrderApproval(currentCart);
    else showStepIndex(index);
  });
}

// ---- Shared helpers

// Errors get their own box so they never read like ordinary progress text.
function showError(target: HTMLElement, error: unknown, fallback: string): void {
  const box = document.createElement("div");
  box.className = "error-box";
  box.setAttribute("role", "alert");
  box.textContent = error instanceof Error ? error.message : fallback;
  target.replaceChildren(box);
  target.hidden = false;
}

// While a request runs, the button that started it shows a spinner and can't be pressed twice.
function markBusy(button: HTMLButtonElement | null): () => void {
  if (!button) return () => undefined;
  const wasDisabled = button.disabled;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  return () => { button.removeAttribute("aria-busy"); button.disabled = wasDisabled; };
}

const money = (value: string | number): string => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(Number(value));
const plain = (value: string | number): string => String(Number(value));

// "6 pieces", "1 clove", "2 bunches"; units such as g, ml and tsp stay as they are.
const COUNTED_UNITS = new Set(["piece", "clove", "can", "pack", "slice", "bunch", "sprig", "pinch", "cup", "inch"]);
function amountText(value: string | number, unit: string | null | undefined): string {
  const number = plain(value);
  if (!unit) return number;
  const many = Number(value) !== 1 && COUNTED_UNITS.has(unit);
  return `${number} ${many ? (/(ch|sh)$/.test(unit) ? `${unit}es` : `${unit}s`) : unit}`;
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${api}${path}`, init).catch(() => {
    throw new Error("Could not reach the local API. Is the backend running on port 8000?");
  });
  if (response.status === 204) return undefined as T;
  const payload = await response.json().catch(() => null) as unknown;
  if (!response.ok) throw new Error(errorDetail(payload, response.status));
  return payload as T;
}

// FastAPI sends a string for our own errors and a list of field errors for 422 validation.
function errorDetail(payload: unknown, status: number): string {
  const detail = (payload as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((item) => (item as { msg?: string }).msg ?? "Invalid input").join("; ");
  return `Request failed (${status})`;
}

function jsonBody(value: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) };
}

const isLive = (): boolean => $<HTMLSelectElement>("#retailer").value === "swiggy_instamart";

function paragraph(text: string, className?: string): HTMLParagraphElement {
  const element = document.createElement("p"); element.textContent = text; if (className) element.className = className; return element;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// Shop names repeat the brand ("Del Monte Del Monte Sliced Olives"); show it once, apart.
function productName(candidate: Candidate): string {
  let name = candidate.display_name.trim();
  const brand = (candidate.brand ?? "").trim();
  if (brand) {
    const lower = brand.toLocaleLowerCase();
    while (name.toLocaleLowerCase().startsWith(`${lower} `)) name = name.slice(brand.length).trim();
  }
  return name;
}

const BASE: Record<string, [string, number]> = { g: ["g", 1], kg: ["g", 1000], ml: ["ml", 1], l: ["ml", 1000], piece: ["piece", 1] };
function perUnitPrice(candidate: Candidate): string | null {
  const base = BASE[candidate.pack_unit];
  if (!base) return null;
  const amount = Number(candidate.pack_quantity) * base[1];
  if (!amount) return null;
  if (base[0] === "piece") return amount > 1 ? `${money(Number(candidate.unit_price) / amount)} each` : null;
  return `${money((Number(candidate.unit_price) / amount) * 100)} per 100 ${base[0]}`;
}

function inBase(quantity: number, unit: string): [string, number] | null {
  const base = BASE[unit];
  return base ? [base[0], quantity * base[1]] : null;
}

// ---- Swiggy connection, shown in the header on every step.
async function refreshConnection(): Promise<boolean> {
  const badge = $("#swiggy-badge");
  const text = $("#swiggy-conn-text");
  const link = $<HTMLAnchorElement>("#swiggy-connect");
  try {
    const connection = await apiRequest<{ connected: boolean }>("/api/v1/retailers/swiggy/status");
    badge.textContent = connection.connected ? "Swiggy connected" : "Swiggy not connected";
    badge.className = `conn-badge ${connection.connected ? "on" : "off"}`;
    text.textContent = connection.connected ? "Connected to Swiggy Instamart" : "Swiggy isn't connected yet";
    $("#swiggy-connection").className = `conn-card ${connection.connected ? "on" : "off"}`;
    const dot = $("#swiggy-connection").querySelector(".conn-dot")!;
    dot.replaceChildren(...(connection.connected ? [iconSvg("check", 14)] : []));
    $("#shop-connected").hidden = !connection.connected;
    $("#swiggy-disconnect").hidden = !connection.connected;
    $("#swiggy-conn-sub").hidden = !connection.connected;
    link.hidden = connection.connected;
    $("#swiggy-connect-hint").hidden = connection.connected;
    $("#address-block").hidden = !connection.connected;
    return connection.connected;
  } catch {
    badge.textContent = "Backend offline";
    badge.className = "conn-badge off";
    text.textContent = "Could not reach the local API.";
    return false;
  }
}

async function refreshSwiggyAddresses(): Promise<void> {
  const status = $("#swiggy-status");
  const addressSelect = $<HTMLSelectElement>("#swiggy-address");
  const done = markBusy($<HTMLButtonElement>("#refresh-swiggy-addresses"));
  status.textContent = "Checking Swiggy connection…";
  try {
    if (!(await refreshConnection())) { status.textContent = "Finish connecting in the Swiggy tab, then press check again."; return; }
    const addresses = await apiRequest<{ id: string; label: string }[]>("/api/v1/retailers/swiggy/addresses");
    addressSelect.replaceChildren();
    for (const address of addresses) {
      const option = el("option", undefined, address.label); option.value = address.id; option.title = address.label; addressSelect.append(option);
    }
    showFullAddress();
    const sub = $("#swiggy-conn-sub");
    sub.textContent = `Searching and ordering use your own Swiggy account · ${addresses.length} saved address${addresses.length === 1 ? "" : "es"}`;
    sub.hidden = false;
    status.textContent = addresses.length ? "" : "No saved Swiggy addresses found. Add one in the Swiggy app, then check again.";
  } catch (error) { showError(status, error, "Could not load Swiggy addresses."); }
  finally { done(); }
}

// A long address is cut to one line in the list; the full text shows under it.
function showFullAddress(): void {
  const select = $<HTMLSelectElement>("#swiggy-address");
  $("#address-full").textContent = select.selectedOptions[0]?.value ? select.selectedOptions[0].textContent ?? "" : "";
}
$<HTMLSelectElement>("#swiggy-address").addEventListener("change", showFullAddress);

$<HTMLButtonElement>("#refresh-swiggy-addresses").addEventListener("click", () => { void refreshSwiggyAddresses(); });

// Sign out of Swiggy on this backend, for example before handing the laptop to someone.
$<HTMLButtonElement>("#swiggy-disconnect").addEventListener("click", async () => {
  if (!window.confirm("Disconnect Swiggy? This app forgets your Swiggy sign-in. Your Swiggy cart and orders don't change, and you can connect again any time.")) return;
  const button = $<HTMLButtonElement>("#swiggy-disconnect");
  button.disabled = true;
  try {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    const result = await apiRequest<{ connected: boolean; revoked: boolean; message: string }>(`/api/v1/retailers/swiggy/disconnect${query}`, { method: "POST" });
    const select = $<HTMLSelectElement>("#swiggy-address");
    select.replaceChildren(new Option("Connect Swiggy to load your addresses", ""));
    $("#address-full").textContent = "";
    $("#swiggy-conn-sub").textContent = "";
    await refreshConnection();
    $("#swiggy-status").textContent = result.message;
  } catch (error) { showError($("#swiggy-status"), error, "Could not disconnect Swiggy."); }
  finally { button.disabled = false; }
});
// Coming back from the Swiggy sign-in tab refreshes the card, and loads addresses once connected.
const syncSwiggy = async (): Promise<void> => {
  if (await refreshConnection() && !$<HTMLSelectElement>("#swiggy-address").value) await refreshSwiggyAddresses();
};
window.addEventListener("focus", () => { void syncSwiggy(); });
void syncSwiggy();

for (const mark of Array.from(document.querySelectorAll<HTMLElement>(".shop-mark[data-icon]"))) mark.append(iconSvg(mark.dataset.icon!, 22));
for (const radio of Array.from(document.querySelectorAll<HTMLInputElement>('input[name="shop"]'))) {
  radio.addEventListener("change", () => {
    const select = $<HTMLSelectElement>("#retailer");
    select.value = radio.value;
    select.dispatchEvent(new Event("change"));
  });
}

$<HTMLSelectElement>("#retailer").addEventListener("change", (event) => {
  const swiggy = (event.currentTarget as HTMLSelectElement).value === "swiggy_instamart";
  $("#swiggy-connect-panel").hidden = !swiggy;
  $("#retailer-mode").classList.toggle("live", swiggy);
  $("#retailer-mode").textContent = swiggy
    ? "Swiggy uses your real account. Nothing in your Swiggy cart or orders changes until you approve that step."
    : "Zepto catalogue, cart and order remain mock-only.";
});

// The backend says when its database is behind the code, so the fix shows before a step fails.
async function checkBackend(): Promise<void> {
  const banner = $("#backend-banner");
  try {
    const health = await apiRequest<{ status: string; database?: string | null }>("/health");
    banner.hidden = health.status === "ok";
    banner.textContent = health.status === "ok" ? "" : (health.database ?? `Backend status: ${health.status}`);
  } catch (error) {
    banner.hidden = false;
    banner.textContent = error instanceof Error ? error.message : "Could not reach the local API.";
  }
}
void checkBackend();

// ---- Step 1: three ways in. Clip the open page, paste a link, or describe a dish.
const SAMPLE_PATH = "sample-recipe.html";
const hasChrome = typeof chrome !== "undefined" && Boolean(chrome.tabs) && Boolean(chrome.runtime?.getURL);
const extensionUrl = (path: string): string => (hasChrome ? chrome.runtime.getURL(path) : path);
let activeTab: { id?: number; url?: string; title?: string } | null = null;

function isSample(url?: string): boolean { return Boolean(url) && url!.startsWith(extensionUrl(SAMPLE_PATH)); }

async function refreshClipTarget(): Promise<void> {
  const target = $("#clip-target");
  const button = $<HTMLButtonElement>("#clip-page");
  if (!hasChrome) { target.textContent = "Clipping works inside Chrome."; button.disabled = true; return; }
  try { [activeTab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true }); } catch { activeTab = null; }
  const url = activeTab?.url;
  if (url && (isSample(url) || /^https?:\/\//.test(url))) {
    const where = isSample(url) ? "the sample recipe" : new URL(url).hostname.replace(/^www\./, "");
    target.textContent = `${activeTab?.title || "This page"} · ${where}`;
    button.disabled = sessionId !== "";
  } else {
    // Chrome hides a tab's address from the panel until the extension may see it. Keep the
    // button on: pressing it asks Chrome, or says what to do if Chrome still won't share it.
    target.textContent = activeTab?.id !== undefined
      ? "Press Clip to read the recipe on the page in this tab."
      : "Open a recipe page in this window, then come back here.";
    button.disabled = sessionId !== "" || activeTab?.id === undefined;
  }
}

if (hasChrome) {
  chrome.tabs.onActivated.addListener(() => { void refreshClipTarget(); });
  chrome.tabs.onUpdated.addListener((_id, change) => { if (change.status === "complete" || change.url) void refreshClipTarget(); });
}
window.addEventListener("focus", () => { void refreshClipTarget(); void checkBackend(); });
void refreshClipTarget();

const jsonldIn = (doc: Document | ParentNode): string[] =>
  Array.from(doc.querySelectorAll('script[type="application/ld+json"]')).map((node) => (node.textContent ?? "").slice(0, 200_000)).slice(0, 12);

async function sampleClip(): Promise<{ url: null; title: string; jsonld: string[] }> {
  const text = await (await fetch(extensionUrl(SAMPLE_PATH))).text();
  return { url: null, title: "Home-style chicken curry (sample)", jsonld: jsonldIn(new DOMParser().parseFromString(text, "text/html")) };
}

// Reading a page needs access to that one site. Chrome asks you once per site; if you say no,
// the backend reads the page from its address instead (the same as pasting the link).
async function siteAccess(url: string): Promise<boolean> {
  if (!chrome.permissions) return false;
  const origins = [`${new URL(url).origin}/*`];
  // Called first thing in the click, so Chrome still sees your click. An already granted
  // site answers yes without asking again.
  try { return await chrome.permissions.request({ origins }); } catch { return false; }
}

// Reads only the page's schema.org data blocks, as text. Nothing on the page is run or sent.
async function tabClip(tab: { id?: number; url?: string; title?: string }): Promise<{ url: string; title: string | null; jsonld: string[] }> {
  let jsonld: string[] = [];
  if (tab.id !== undefined && chrome.scripting && await siteAccess(tab.url!)) {
    try {
      const [result] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => Array.from(document.querySelectorAll('script[type="application/ld+json"]')).map((node) => (node.textContent ?? "").slice(0, 200_000)).slice(0, 12),
      });
      jsonld = (result?.result as string[] | undefined) ?? [];
    } catch { jsonld = []; } // the backend fetches the page instead
  }
  return { url: tab.url!, title: tab.title ?? null, jsonld };
}

async function startSession(body: Record<string, unknown>, button: HTMLButtonElement | null, waiting: string): Promise<void> {
  statusMessage.textContent = waiting;
  const done = markBusy(button);
  try {
    const payload = await apiRequest<Session>("/api/v1/sessions", jsonBody({ ...body, servings: Number($<HTMLInputElement>("#servings").value) }));
    sessionId = payload.session_id;
    done();
    statusMessage.textContent = "";
    lockStep(0);
    showRecipe(payload.recipe);
  } catch (error) {
    done();
    showError(statusMessage, error, "Could not reach the local API.");
  }
}

$<HTMLButtonElement>("#clip-page").addEventListener("click", async (event) => {
  const button = event.currentTarget as HTMLButtonElement;
  if (!activeTab?.url) await refreshClipTarget();
  const url = activeTab?.url;
  if (!url || !(isSample(url) || /^https?:\/\//.test(url))) {
    showError(statusMessage, new Error(
      "Chrome isn't letting the panel see this tab. In the extension folder run npm run build, press Reload on the extension in chrome://extensions, then try again. Or paste the page's link in B.",
    ), "");
    return;
  }
  let clipped: Awaited<ReturnType<typeof tabClip>> | Awaited<ReturnType<typeof sampleClip>>;
  if (isSample(url)) clipped = await sampleClip();
  else {
    clipped = await tabClip(activeTab!);
    if (clipped.jsonld.length === 0) statusMessage.textContent = "Chrome didn't allow reading this page, so the backend reads it from its link instead…";
  }
  await startSession({ clipped }, button, clipped.jsonld.length ? `Reading ${clipped.title ?? "the page"}…` : statusMessage.textContent || "Reading the page from its link…");
});

$<HTMLButtonElement>("#use-sample").addEventListener("click", async (event) => {
  await startSession({ clipped: await sampleClip() }, event.currentTarget as HTMLButtonElement, "Reading the sample recipe…");
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const dish = $<HTMLTextAreaElement>("#dish").value.trim();
  const recipeUrl = $<HTMLInputElement>("#url").value.trim();
  if (!dish && !recipeUrl) { showError(statusMessage, new Error("Clip a page, paste a recipe link, or describe a dish."), ""); return; }
  const button = form.querySelector<HTMLButtonElement>("button[type=submit]");
  if (recipeUrl) await startSession({ recipe_url: recipeUrl }, button, "Reading the recipe page…");
  else await startSession({ dish }, button, "Writing a recipe for your dish…");
});

// ---- Step 2: recipe, as an editable table and a numbered list of steps
const UNITS = ["", "g", "kg", "ml", "l", "tsp", "tbsp", "cup", "piece", "clove", "pinch", "bunch", "sprig", "can", "pack", "slice"];

function ingredientRow(item: Ingredient): HTMLElement {
  const row = el("div", "ing-row"); row.setAttribute("role", "row");
  let icon = ingredientIcon(item.name, 22);
  const quantity = el("input", "ing-qty"); quantity.type = "number"; quantity.min = "0"; quantity.step = "any";
  quantity.value = item.quantity === null || item.quantity === undefined ? "" : plain(item.quantity); quantity.setAttribute("aria-label", "Quantity");
  const unit = el("select", "ing-unit"); unit.setAttribute("aria-label", "Unit");
  const units = item.unit && !UNITS.includes(item.unit) ? [...UNITS, item.unit] : UNITS;
  for (const value of units) { const option = el("option", undefined, value || "-"); option.value = value; unit.append(option); }
  unit.value = item.unit ?? "";
  const name = el("input", "ing-name"); name.value = item.name; name.setAttribute("aria-label", "Ingredient");
  name.addEventListener("input", () => { const next = ingredientIcon(name.value, 22); icon.replaceWith(next); icon = next; });
  const note = el("input", "ing-note"); note.value = item.preparation_note ?? ""; note.placeholder = "note"; note.setAttribute("aria-label", "Note");
  const remove = el("button", "icon-button", "×"); remove.type = "button"; remove.title = "Remove"; remove.setAttribute("aria-label", `Remove ${item.name}`);
  remove.addEventListener("click", () => row.remove());
  if (item.optional) row.classList.add("optional");
  row.append(icon, quantity, unit, name, note, remove);
  return row;
}

function stepItem(text: string): HTMLLIElement {
  const li = el("li");
  const area = el("textarea", "step-text"); area.value = text; area.rows = 1; area.setAttribute("aria-label", "Step");
  const grow = (): void => { area.style.height = "auto"; area.style.height = `${area.scrollHeight + 2}px`; };
  area.addEventListener("input", grow);
  const remove = el("button", "icon-button", "×"); remove.type = "button"; remove.title = "Remove step"; remove.setAttribute("aria-label", "Remove step");
  remove.addEventListener("click", () => li.remove());
  li.append(area, remove);
  requestAnimationFrame(grow);
  return li;
}

function lineFor(item: Ingredient): string {
  if (item.source_text) return item.source_text;
  const many = Number(item.quantity ?? 0) > 1;
  const unit = item.unit === "piece" ? "" : item.unit === "clove" && many ? "cloves" : item.unit ?? "";
  const amount = [item.quantity === null || item.quantity === undefined ? "" : plain(item.quantity), unit].filter(Boolean).join(" ");
  return `${amount ? `${amount} ` : ""}${item.name}${item.preparation_note ? `, ${item.preparation_note}` : ""}`;
}

function showRecipe(recipe: Recipe): void {
  currentRecipe = recipe;
  $<HTMLInputElement>("#title").value = recipe.title;
  const table = $("#ingredient-table"); table.replaceChildren();
  const head = el("div", "ing-row ing-head"); head.setAttribute("role", "row");
  for (const label of ["", "Qty", "Unit", "Ingredient", "Note", ""]) head.append(el("span", undefined, label));
  table.append(head);
  for (const item of recipe.ingredients) table.append(ingredientRow(item));
  const stepsList = $("#step-list"); stepsList.replaceChildren();
  for (const text of recipe.instructions) stepsList.append(stepItem(text));
  const image = $("#dish-image"); image.replaceChildren();
  if (recipe.image_url) {
    const img = el("img"); img.src = recipe.image_url; img.alt = recipe.title; img.referrerPolicy = "no-referrer";
    img.addEventListener("error", () => { image.replaceChildren(iconSvg("pot", 56)); });
    image.append(img);
  } else image.append(iconSvg("pot", 56));
  const meta = [`${recipe.servings} serving${recipe.servings === 1 ? "" : "s"}`, `${recipe.ingredients.length} ingredients`, `${recipe.instructions.length} steps`];
  $("#recipe-meta").replaceChildren(document.createTextNode(meta.join(" · ")));
  if (recipe.source_url) {
    const link = el("a", undefined, "source"); link.href = recipe.source_url; link.target = "_blank"; link.rel = "noreferrer";
    $("#recipe-meta").append(document.createTextNode(" · "), link);
  }
  const servingsNote = $("#servings-note");
  servingsNote.textContent = recipe.servings_note ?? "";
  servingsNote.hidden = !recipe.servings_note;
  showStep($("#recipe-card"));
}

$<HTMLButtonElement>("#add-ingredient").addEventListener("click", () => {
  const row = ingredientRow({ name: "", quantity: null, unit: null, optional: false, preparation_note: null, source_text: null });
  $("#ingredient-table").append(row); row.querySelector<HTMLInputElement>(".ing-qty")!.focus();
});
$<HTMLButtonElement>("#add-step").addEventListener("click", () => { const item = stepItem(""); $("#step-list").append(item); item.querySelector("textarea")!.focus(); });

// "Edit as text" swaps the table for one line per ingredient, parsed again on the server.
$<HTMLButtonElement>("#toggle-text").addEventListener("click", () => {
  const text = $<HTMLTextAreaElement>("#ingredients");
  const table = $("#ingredient-table");
  const toText = text.hidden;
  if (toText) {
    text.value = tableIngredients().map(lineFor).join("\n");
  } else {
    const lines = text.value.split("\n").map((line) => line.trim()).filter(Boolean);
    table.querySelectorAll(".ing-row:not(.ing-head)").forEach((row) => row.remove());
    for (const line of lines) table.append(ingredientRow({ name: line, quantity: null, unit: null, optional: false, preparation_note: null, source_text: line }));
  }
  text.hidden = !toText; table.hidden = toText;
  if (toText) text.style.height = `${Math.max(180, text.scrollHeight + 4)}px`;
  $("#add-ingredient").hidden = toText;
  $("#toggle-text").textContent = toText ? "Back to the table" : "Edit as text";
});

function tableIngredients(): Ingredient[] {
  return Array.from(document.querySelectorAll<HTMLElement>("#ingredient-table .ing-row:not(.ing-head)")).map((row) => {
    const name = row.querySelector<HTMLInputElement>(".ing-name")!.value.trim();
    const quantity = row.querySelector<HTMLInputElement>(".ing-qty")!.value.trim();
    const unit = row.querySelector<HTMLSelectElement>(".ing-unit")!.value;
    const note = row.querySelector<HTMLInputElement>(".ing-note")!.value.trim();
    // A row typed as one line ("2 onions, sliced") with no quantity is parsed on the server.
    const asLine = !quantity && !unit && /^\d/.test(name);
    return { name, quantity: quantity || null, unit: unit || null, optional: row.classList.contains("optional"), preparation_note: note || null, source_text: asLine ? name : null };
  }).filter((item) => item.name !== "");
}

$<HTMLButtonElement>("#confirm").addEventListener("click", async () => {
  const text = $<HTMLTextAreaElement>("#ingredients");
  const ingredients = text.hidden
    ? tableIngredients()
    : text.value.split("\n").map((line) => line.trim()).filter(Boolean).map((source_text) => ({ name: source_text, quantity: null, unit: null, optional: false, preparation_note: null, source_text }));
  const recipe: Recipe = {
    title: $<HTMLInputElement>("#title").value.trim(),
    servings: Number($<HTMLInputElement>("#servings").value),
    ingredients,
    instructions: Array.from(document.querySelectorAll<HTMLTextAreaElement>("#step-list textarea")).map((area) => area.value.trim()).filter(Boolean),
    source_url: currentRecipe?.source_url ?? null,
    image_url: currentRecipe?.image_url ?? null,
    page_servings: currentRecipe?.page_servings ?? null,
    servings_note: currentRecipe?.servings_note ?? null,
  };
  const message = $("#confirmed");
  const done = markBusy($<HTMLButtonElement>("#confirm"));
  try {
    const confirmedSession = await apiRequest<Session>(`/api/v1/sessions/${sessionId}/recipe/confirm`, jsonBody({ recipe }));
    done();
    currentRecipe = confirmedSession.recipe;
    populateRecipeIngredientChoices(confirmedSession.recipe.ingredients);
    message.textContent = "";
    lockStep(1);
    showStep($("#pantry-card"));
    await refreshPantry();
  } catch (error) { done(); showError(message, error, "Could not reach the local API."); }
});

// ---- Step 3: pantry. Saved staples are names only; today's answers are what count.
type Staple = { id: number; name: string; quantity: string | null; unit: string | null; last_confirmed: string | null };
type Answer = "buy" | "some" | "enough";
let staples: Staple[] = [];
const answers = new Map<number, { answer: Answer; quantity: string }>();

function ago(iso: string | null): string {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

const NOT_KEPT_KEY = "r2b.basicsNotKept";
function notKept(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(NOT_KEPT_KEY) ?? "[]") as string[]); } catch { return new Set(); }
}
function setNotKept(values: Set<string>): void { try { localStorage.setItem(NOT_KEPT_KEY, JSON.stringify([...values])); } catch { /* storage off: the choice lasts until the panel closes */ } }

function renderBasics(): void {
  const skip = notKept();
  const used = new Set(recipeIngredients.map((ingredient) => kitchenBasic(ingredient.name)).filter(Boolean));
  const target = $("#basics-chips"); target.replaceChildren();
  for (const basic of KITCHEN_BASICS) {
    const chip = el("button", "chip"); chip.type = "button";
    const on = !skip.has(basic.label);
    chip.classList.add(on ? "picked" : "none");
    if (used.has(basic.label)) chip.classList.add("active");
    chip.setAttribute("aria-pressed", String(on));
    chip.title = on ? "You keep this. Tap if you don't." : "You don't keep this. Tap if you do.";
    chip.append(ingredientIcon(basic.label, 16), el("span", undefined, basic.label));
    if (on) chip.append(iconSvg("check", 14));
    chip.addEventListener("click", () => {
      const next = notKept();
      if (next.has(basic.label)) next.delete(basic.label); else next.add(basic.label);
      setNotKept(next);
      // Rows for this basic follow the switch; your own answers on other rows stay.
      recipeIngredients.forEach((ingredient, index) => {
        if (kitchenBasic(ingredient.name) === basic.label) answers.set(index, { answer: next.has(basic.label) ? "buy" : "enough", quantity: "" });
      });
      void refreshPantry();
    });
    target.append(chip);
  }
}

async function refreshPantry(): Promise<void> {
  try { staples = await apiRequest<Staple[]>("/api/v1/pantry"); } catch { staples = []; }
  const skip = notKept();
  const known = new Map(staples.map((item) => [item.name.trim().toLocaleLowerCase(), item]));
  const list = $("#pantry-list"); list.replaceChildren();
  let usual = 0;
  recipeIngredients.forEach((ingredient, index) => {
    const staple = known.get(ingredient.name.trim().toLocaleLowerCase());
    const basic = kitchenBasic(ingredient.name);
    const isBasic = Boolean(basic && !skip.has(basic));
    if (staple || isBasic) usual++;
    // Basics you keep start marked "have enough"; everything else starts as "buy".
    const state = answers.get(index) ?? { answer: (isBasic ? "enough" : "buy") as Answer, quantity: "" };
    answers.set(index, state);
    const row = el("div", "pantry-item"); row.setAttribute("role", "listitem");
    if (staple || isBasic) row.classList.add("usual");
    const text = el("div", "pantry-text");
    text.append(el("strong", undefined, ingredient.name));
    const amount = ingredient.quantity === null || ingredient.quantity === undefined ? "amount not given" : `recipe needs ${plain(ingredient.quantity)} ${ingredient.unit ?? ""}`.trim();
    const why = isBasic ? "kitchen basic" : staple ? `usually have, last said ${ago(staple.last_confirmed)}` : "";
    text.append(el("small", undefined, why ? `${amount} · ${why}` : amount));
    const choice = el("div", "segmented"); choice.setAttribute("role", "radiogroup"); choice.setAttribute("aria-label", `Do you have ${ingredient.name}?`);
    const some = el("div", "some-amount");
    const qty = el("input"); qty.type = "number"; qty.min = "0"; qty.step = "any"; qty.value = state.quantity; qty.placeholder = "how much"; qty.setAttribute("aria-label", `How much ${ingredient.name} you have`);
    qty.addEventListener("input", () => { state.quantity = qty.value; });
    some.append(qty, el("span", undefined, ingredient.unit ?? ""));
    const options: [Answer, string][] = [["buy", "Buy"], ["some", "Some"], ["enough", "Have enough"]];
    const buttons: HTMLButtonElement[] = [];
    const paint = (): void => {
      buttons.forEach((b) => { const on = b.dataset.answer === state.answer; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
      some.hidden = state.answer !== "some";
      row.dataset.answer = state.answer;
    };
    for (const [value, label] of options) {
      if (value === "some" && (ingredient.quantity === null || ingredient.quantity === undefined)) continue;
      const button = el("button", "seg", label); button.type = "button"; button.dataset.answer = value; button.setAttribute("role", "radio");
      button.addEventListener("click", () => { state.answer = value; paint(); if (value === "some") qty.focus(); });
      buttons.push(button); choice.append(button);
    }
    paint();
    row.append(ingredientIcon(ingredient.name, 24), text, choice, some);
    list.append(row);
  });
  $("#have-staples").hidden = usual === 0;
  $("#have-staples").textContent = `Mark my ${usual} usual staple${usual === 1 ? "" : "s"} and basics as Have enough`;
  renderStaples();
  renderBasics();
}

function renderStaples(): void {
  const manage = $("#staples-manage");
  const target = $("#staple-list"); target.replaceChildren();
  manage.hidden = staples.length === 0;
  for (const staple of staples) {
    const row = el("div", "staple-row");
    row.append(ingredientIcon(staple.name, 18), el("span", undefined, staple.name), el("small", undefined, ago(staple.last_confirmed)));
    const forget = el("button", "link-button", "Forget"); forget.type = "button";
    forget.addEventListener("click", async () => {
      try { await apiRequest(`/api/v1/pantry/${staple.id}`, { method: "DELETE" }); await refreshPantry(); }
      catch (error) { showError($("#pantry-results"), error, "Could not forget that staple."); }
    });
    row.append(forget); target.append(row);
  }
}

$<HTMLButtonElement>("#have-staples").addEventListener("click", () => {
  const known = new Set(staples.map((item) => item.name.trim().toLocaleLowerCase()));
  const skip = notKept();
  recipeIngredients.forEach((ingredient, index) => {
    const basic = kitchenBasic(ingredient.name);
    if (known.has(ingredient.name.trim().toLocaleLowerCase()) || (basic && !skip.has(basic))) answers.set(index, { answer: "enough", quantity: "" });
  });
  void refreshPantry();
});

function populateRecipeIngredientChoices(ingredients: Ingredient[]): void {
  recipeIngredients = ingredients;
  answers.clear();
}

let toBuyCount = 0;
function showPantrySummary(items: Missing[]): void {
  const target = $("#pantry-summary");
  target.replaceChildren();
  const covered = items.filter((item) => !item.uncertain && Number(item.missing_quantity ?? 0) <= 0).length;
  const missing = items.filter((item) => !item.uncertain && Number(item.missing_quantity ?? 0) > 0).length;
  const uncertain = items.filter((item) => item.uncertain).length;
  toBuyCount = missing;
  const heading = el("h3", undefined, `${missing} to buy · ${covered} in your pantry${uncertain ? ` · ${uncertain} with no amount` : ""}`);
  const details = el("details", "ingredient-breakdown keep-live");
  details.append(el("summary", undefined, "See every ingredient"));
  const list = el("div", "ingredient-status-list");
  for (const item of items) {
    const isCovered = (item as Missing & { enough?: boolean }).enough || (!item.uncertain && Number(item.missing_quantity ?? 0) <= 0);
    const row = el("div", `ingredient-status ${item.uncertain ? "needs-review" : isCovered ? "covered" : "to-buy"}`);
    const name = el("strong"); name.append(ingredientIcon(item.name, 16), document.createTextNode(` ${item.name}`));
    const amount = el("span", undefined, (item as Missing & { enough?: boolean }).enough ? "You have enough" : item.uncertain ? "No amount, not searched" : isCovered ? "In your pantry" : `Need ${amountText(item.missing_quantity ?? 0, item.unit)}`);
    row.append(name, amount); list.append(row);
  }
  details.append(list);
  target.append(heading, details); target.hidden = false;
}

async function checkPantry(assumeNone: boolean, button: HTMLButtonElement): Promise<void> {
  const pantryTarget = $("#pantry-results");
  const have: { name: string; quantity: string | null; unit: string | null }[] = [];
  for (const [index, state] of answers) {
    const ingredient = recipeIngredients[index];
    if (!ingredient || state.answer === "buy") continue;
    if (state.answer === "some") {
      if (!state.quantity || Number(state.quantity) <= 0) continue;
      have.push({ name: ingredient.name, quantity: state.quantity, unit: ingredient.unit });
    } else have.push({ name: ingredient.name, quantity: null, unit: ingredient.unit });
  }
  pantryTarget.textContent = "Working out what to buy…";
  const done = markBusy(button);
  try {
    const missing = await apiRequest<Missing[]>(`/api/v1/sessions/${sessionId}/pantry/check`, jsonBody({ assume_none: assumeNone, have: assumeNone ? [] : have, remember: $<HTMLInputElement>("#remember-staples").checked }));
    done();
    pantryTarget.textContent = "";
    showPantrySummary(missing);
    lockStep(2);
    showStep($("#shopping-card"));
    if (isLive()) void refreshSwiggyAddresses();
  } catch (error) { done(); showError(pantryTarget, error, "Pantry check failed."); }
}

$<HTMLButtonElement>("#check-pantry").addEventListener("click", (event) => { void checkPantry(false, event.currentTarget as HTMLButtonElement); });
$<HTMLButtonElement>("#check-none").addEventListener("click", (event) => { void checkPantry(true, event.currentTarget as HTMLButtonElement); });

// ---- Step 4: products, one ingredient at a time, Next at the top
$<HTMLButtonElement>("#search-products").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("#search-products");
  const resultTarget = $("#product-results");
  const progress = $("#search-progress");
  const progressText = $("#search-progress-text");
  resultTarget.replaceChildren();
  $("#product-area").hidden = true;
  selectedProducts.clear(); productGroups = []; activeProductIndex = 0;
  const done = markBusy(button);
  const started = Date.now();
  const what = `${isLive() ? "Searching Swiggy" : "Searching the mock shop"}${toBuyCount ? ` for ${toBuyCount} ingredient${toBuyCount === 1 ? "" : "s"}` : ""}`;
  progressText.textContent = `${what}…`;
  progress.hidden = false;
  const tick = window.setInterval(() => { progressText.textContent = `${what}… ${Math.round((Date.now() - started) / 1000)} s`; }, 1000);
  try {
    const retailer = $<HTMLSelectElement>("#retailer").value;
    await apiRequest(`/api/v1/sessions/${sessionId}/retailer`, jsonBody({ retailer }));
    const address_id = retailer === "swiggy_instamart" ? $<HTMLSelectElement>("#swiggy-address").value : null;
    productGroups = await apiRequest<ProductResults[]>(`/api/v1/sessions/${sessionId}/products/search`, jsonBody({ address_id }));
    // Suggestions start selected: the agent's pick first, else the best value. You confirm on Review.
    productGroups.forEach((group, index) => {
      if (group.pick_product_id) selectedProducts.set(index, { retailer_product_id: group.pick_product_id, quantity: group.pick_quantity ?? 1, why: "agent" });
      else if (group.best_value_product_id) selectedProducts.set(index, { retailer_product_id: group.best_value_product_id, quantity: group.best_value_quantity ?? 1, why: "value" });
    });
    progress.hidden = true;
    $("#product-area").hidden = false;
    renderProductGroup();
  } catch (error) {
    progress.hidden = true;
    $("#product-area").hidden = false;
    $("#product-area").querySelectorAll<HTMLElement>(".product-pager, #ingredient-chips, #preview-cart").forEach((node) => { node.hidden = true; });
    showError(resultTarget, error, "Product search failed.");
  } finally { window.clearInterval(tick); done(); }
});

function renderChips(): void {
  const chips = $("#ingredient-chips"); chips.replaceChildren(); chips.hidden = false;
  productGroups.forEach((group, index) => {
    const chip = el("button", "chip"); chip.type = "button";
    const state = group.candidates.length === 0 ? "none" : selectedProducts.has(index) ? "picked" : "open";
    chip.classList.add(state);
    if (index === activeProductIndex) chip.classList.add("active");
    chip.title = state === "none" ? "Not available" : state === "picked" ? "Picked" : "Not picked yet";
    chip.append(ingredientIcon(group.ingredient_name, 16), el("span", undefined, group.ingredient_name));
    if (state === "picked") chip.append(iconSvg("check", 14));
    chip.addEventListener("click", () => { activeProductIndex = index; renderProductGroup(); });
    chips.append(chip);
  });
}

function stepper(value: number, onChange: (next: number) => void): HTMLElement {
  const box = el("div", "stepper");
  const minus = el("button", "icon-button", "−"); minus.type = "button"; minus.setAttribute("aria-label", "One pack fewer");
  const input = el("input"); input.type = "number"; input.min = "1"; input.max = "50"; input.value = String(value); input.setAttribute("aria-label", "Number of packs");
  const plus = el("button", "icon-button", "+"); plus.type = "button"; plus.setAttribute("aria-label", "One pack more");
  const set = (next: number): void => { const clamped = Math.min(50, Math.max(1, Math.round(next) || 1)); input.value = String(clamped); onChange(clamped); };
  minus.addEventListener("click", (event) => { event.preventDefault(); set(Number(input.value) - 1); });
  plus.addEventListener("click", (event) => { event.preventDefault(); set(Number(input.value) + 1); });
  input.addEventListener("change", () => set(Number(input.value)));
  box.append(minus, input, plus);
  return box;
}

function packsText(packs: number, price: string): string {
  return packs > 1 ? `${packs} packs · ${money(Number(price) * packs)}` : "1 pack";
}

function renderProductGroup(): void {
  const target = $("#product-results");
  target.replaceChildren();
  const pager = document.querySelector<HTMLElement>("#product-area .product-pager")!;
  const preview = $<HTMLButtonElement>("#preview-cart");
  if (productGroups.length === 0) {
    target.append(paragraph("Nothing is missing from the pantry.", "empty"));
    pager.hidden = true; preview.hidden = true; $("#ingredient-chips").hidden = true; return;
  }
  renderChips();
  const item = productGroups[activeProductIndex];
  const head = el("div", "ingredient-head");
  head.append(ingredientIcon(item.ingredient_name, 28));
  const headText = el("div");
  headText.append(el("h3", undefined, item.ingredient_name), el("p", "meta", `Need ${amountText(item.missing_quantity, item.unit)}${item.query ? ` · also searched “${item.query}”` : ""}`));
  head.append(headText);
  target.append(head);
  if (item.candidates.length === 0) {
    const hidden = item.hidden ? ` ${item.hidden} result${item.hidden === 1 ? "" : "s"} did not match and ${item.hidden === 1 ? "was" : "were"} hidden.` : "";
    target.append(paragraph(isLive() ? `Not available on Swiggy here.${hidden} Skip it, or buy it elsewhere.` : `Not in the mock catalogue.${hidden}`, "not-available"));
  }
  const list = el("div", "candidates"); list.setAttribute("role", "radiogroup"); list.setAttribute("aria-label", `Products for ${item.ingredient_name}`);
  // One recommendation per ingredient, shown first: the AI model's pick when the agent ran,
  // otherwise the plain-code best value. Both say why.
  const recommendedId = item.pick_product_id ?? item.best_value_product_id ?? null;
  const ordered = [...item.candidates].sort((a, b) => Number(b.retailer_product_id === recommendedId) - Number(a.retailer_product_id === recommendedId));
  for (const candidate of ordered) {
    const saved = selectedProducts.get(activeProductIndex);
    const chosen = saved?.retailer_product_id === candidate.retailer_product_id;
    const option = el("label", "candidate");
    if (chosen) option.classList.add("chosen");
    if (!candidate.available) option.classList.add("out");
    const radio = el("input"); radio.type = "radio"; radio.name = `ingredient-${activeProductIndex}`; radio.value = candidate.retailer_product_id; radio.checked = chosen; radio.disabled = !candidate.available;
    const media = el("div", "media");
    if (candidate.image_url) { const img = el("img"); img.src = candidate.image_url; img.alt = ""; img.referrerPolicy = "no-referrer"; img.addEventListener("error", () => media.replaceChildren(ingredientIcon(item.ingredient_name, 26))); media.append(img); }
    else media.append(ingredientIcon(item.ingredient_name, 26));
    const body = el("div", "cand-body");
    if (candidate.brand) body.append(el("span", "brand", candidate.brand));
    const pname = el("span", "pname", productName(candidate)); pname.title = candidate.display_name;
    body.append(pname);
    const facts = el("div", "facts");
    facts.append(el("span", "size", `${plain(candidate.pack_quantity)} ${candidate.pack_unit}`));
    const unitPrice = perUnitPrice(candidate); if (unitPrice) facts.append(el("span", "unit-price", unitPrice));
    if (!candidate.available) facts.append(el("span", "badge out", "Out of stock"));
    body.append(facts);
    const badges = el("div", "badges");
    const isRecommended = candidate.retailer_product_id === recommendedId;
    if (isRecommended) {
      option.classList.add("recommended");
      const ribbon = el("div", "rec-ribbon");
      ribbon.append(iconSvg("star", 14), el("span", undefined, "Recommended"));
      const why = item.pick_product_id === candidate.retailer_product_id
        ? `AI model: ${item.pick_reason ?? "best fit for the amount and price"}`
        : item.best_value_note ? `Best value: ${item.best_value_note}` : "";
      option.append(ribbon);
      if (why) body.append(el("span", "rec-why", why));
    }
    if (item.best_value_product_id === candidate.retailer_product_id && item.pick_product_id && item.pick_product_id !== candidate.retailer_product_id) {
      badges.append(el("span", "badge value", `Best value${item.best_value_note ? `: ${item.best_value_note}` : ""}`));
    }
    if (badges.childElementCount) body.append(badges);
    const side = el("div", "cand-side");
    side.append(el("span", "price", money(candidate.unit_price)));
    const packs = chosen ? saved!.quantity : candidate.recommended_quantity ?? 1;
    const total = el("span", "line-total", packsText(packs, candidate.unit_price));
    const step = stepper(packs, (next) => {
      total.textContent = packsText(next, candidate.unit_price);
      if (radio.checked) selectedProducts.set(activeProductIndex, { retailer_product_id: candidate.retailer_product_id, quantity: next, why: "you" });
    });
    side.append(step, total);
    radio.addEventListener("change", () => {
      selectedProducts.set(activeProductIndex, { retailer_product_id: candidate.retailer_product_id, quantity: Number(step.querySelector("input")!.value), why: "you" });
      list.querySelectorAll(".candidate").forEach((node) => node.classList.toggle("chosen", node === option));
      renderChips();
      preview.textContent = `Review my basket (${selectedProducts.size} of ${productGroups.length} picked)`;
    });
    option.append(radio, media, body, side);
    list.append(option);
  }
  target.append(list);
  if (selectedProducts.has(activeProductIndex)) {
    const skip = el("button", "link-button", "Don't buy this one"); skip.type = "button";
    skip.addEventListener("click", () => { selectedProducts.delete(activeProductIndex); renderProductGroup(); });
    target.append(skip);
  }
  pager.hidden = false;
  $("#product-position").textContent = `Ingredient ${activeProductIndex + 1} of ${productGroups.length}`;
  $<HTMLButtonElement>("#product-prev").disabled = activeProductIndex === 0;
  const last = activeProductIndex === productGroups.length - 1;
  $<HTMLButtonElement>("#product-next").disabled = last;
  $<HTMLButtonElement>("#product-next").textContent = last ? "Last one" : `Next: ${productGroups[activeProductIndex + 1].ingredient_name} →`;
  $<HTMLButtonElement>("#product-prev").textContent = activeProductIndex === 0 ? "Back" : `Back: ${productGroups[activeProductIndex - 1].ingredient_name}`;
  preview.hidden = false;
  preview.textContent = `Review my basket (${selectedProducts.size} of ${productGroups.length} picked)`;
}

$<HTMLButtonElement>("#product-prev").addEventListener("click", () => { activeProductIndex--; renderProductGroup(); });
$<HTMLButtonElement>("#product-next").addEventListener("click", () => { activeProductIndex++; renderProductGroup(); });

// ---- Step 5: review, the recipe's need next to what you picked
function renderCompare(): void {
  const target = $("#compare"); target.replaceChildren();
  const head = el("div", "cmp-row cmp-head"); head.setAttribute("role", "row");
  for (const label of ["Recipe needs", "You're buying", "Cost"]) head.append(el("span", undefined, label));
  target.append(head);
  let total = 0;
  productGroups.forEach((group, index) => {
    const row = el("div", "cmp-row"); row.setAttribute("role", "row");
    const need = el("span", "cmp-need"); need.append(ingredientIcon(group.ingredient_name, 18), el("span", undefined, `${group.ingredient_name}, ${plain(group.missing_quantity)} ${group.unit}`));
    const pick = selectedProducts.get(index);
    const candidate = pick ? group.candidates.find((c) => c.retailer_product_id === pick.retailer_product_id) : undefined;
    if (!pick || !candidate) {
      row.classList.add("skipped");
      row.append(need, el("span", "cmp-buy", group.candidates.length ? "Not buying" : "Not available"), el("span", "cmp-cost", "-"));
    } else {
      const cost = Number(candidate.unit_price) * pick.quantity; total += cost;
      const buy = el("span", "cmp-buy");
      buy.append(el("strong", undefined, `${pick.quantity} × ${candidate.brand ? `${candidate.brand} ` : ""}${productName(candidate)}`), el("small", undefined, `${plain(candidate.pack_quantity)} ${candidate.pack_unit} each`));
      const needBase = inBase(Number(group.missing_quantity), group.unit);
      const haveBase = inBase(Number(candidate.pack_quantity) * pick.quantity, candidate.pack_unit);
      let fit = "Check the amount";
      if (needBase && haveBase && needBase[0] === haveBase[0]) fit = haveBase[1] >= needBase[1] ? (haveBase[1] > needBase[1] * 2 ? "Covers it, with plenty left" : "Covers it") : "Less than the recipe needs";
      buy.append(el("small", `fit ${fit.startsWith("Less") ? "short" : fit.startsWith("Covers") ? "ok" : ""}`, fit));
      buy.append(el("small", "why", pick.why === "agent" ? "Recommended by the AI model" : pick.why === "value" ? "Recommended: best value" : "Your pick"));
      row.append(need, buy, el("span", "cmp-cost", money(cost)));
    }
    target.append(row);
  });
  const foot = el("div", "cmp-row cmp-foot"); foot.append(el("span", undefined, "From search prices"), el("span"), el("span", "cmp-cost", money(total)));
  target.append(foot);
}

function renderCart(target: HTMLElement, cart: Cart): void {
  target.replaceChildren();
  target.append(el("h3", undefined, cart.live ? (cart.estimated ? "Your Swiggy cart after the update" : "Your Swiggy cart now") : "Exact cart contents"));
  if (cart.replaces && cart.replaces.length) target.append(paragraph(`Your Swiggy cart already has ${cart.replaces.join(", ")}. Approving replaces the whole cart with the items below.`, "warning"));
  const list = el("ul");
  for (const item of cart.items) {
    const row = el("li");
    row.append(ingredientIcon(item.product.ingredient_name, 16), el("span", "what", `${item.quantity} × ${item.product.brand ? `${item.product.brand} ` : ""}${productName(item.product)} (${plain(item.product.pack_quantity)} ${item.product.pack_unit})`), el("span", "amount", money(item.line_total)));
    if (item.note) row.append(el("p", "line-note", item.note));
    list.append(row);
  }
  target.append(list);
  if (cart.bill_lines && cart.bill_lines.length) {
    const bill = el("dl", "bill");
    for (const line of cart.bill_lines) bill.append(el("dt", undefined, line.label), el("dd", undefined, line.value));
    target.append(bill);
  }
  const total = el("p", "total");
  total.append(el("span", undefined, cart.estimated ? "Estimated total" : "To pay"), el("span", undefined, money(cart.payable_amount)));
  target.append(total);
  if (cart.address_mismatch) target.append(addressCheck(cart));
  else if (cart.address_label) target.append(paragraph(`Delivering to: ${cart.address_label}`));
  for (const notice of cart.notices ?? []) target.append(paragraph(notice, "warning"));
}

// Swiggy's cart can be set to another saved address (for example, changed in the app).
// Show both and offer one press that updates the cart with your chosen address.
function chosenAddressLabel(): string {
  const select = $<HTMLSelectElement>("#swiggy-address");
  return select.selectedOptions[0]?.value ? select.selectedOptions[0].textContent ?? "" : "the address you chose";
}

function addressCheck(cart: Cart): HTMLElement {
  const box = el("div", "address-check keep-live");
  box.append(paragraph("Your Swiggy cart is set to a different delivery address than the one you picked here."));
  const both = el("dl");
  both.append(el("dt", undefined, "Swiggy cart"), el("dd", undefined, cart.address_label || "Another saved address"),
    el("dt", undefined, "You picked"), el("dd", undefined, chosenAddressLabel()));
  box.append(both);
  if (!cart.estimated) {
    const fix = el("button", "keep-live", "Update the cart with my address"); fix.type = "button";
    fix.addEventListener("click", () => { void useChosenAddress(fix); });
    const again = el("button", "keep-live secondary", "Check the address again"); again.type = "button";
    again.addEventListener("click", () => { void checkAddressAgain(again); });
    box.append(fix, paragraph("This updates your Swiggy cart again with the same items, delivered to the address you picked.", "meta"),
      again, paragraph("If the update doesn't change it, choose your address in the Swiggy app, then check again here.", "meta"));
  }
  return box;
}

async function useChosenAddress(button: HTMLButtonElement): Promise<void> {
  const status = $("#verified-cart");
  const done = markBusy(button);
  try {
    // Reopen the product step on the server, then send the same approved items again.
    await apiRequest<Session>(`/api/v1/sessions/${sessionId}/rewind`, jsonBody({ to: "products" }));
    await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/approve`, jsonBody({ selections: cartSelections, approved: true }));
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart`);
    done();
    showVerifiedCart(currentCart);
  } catch (error) { done(); showError(status, error, "Could not update the cart's address."); }
}

async function checkAddressAgain(button: HTMLButtonElement): Promise<void> {
  const done = markBusy(button);
  const read = () => apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart`);
  try {
    // A new address makes this a changed cart: the first read says so, the next one returns
    // it, and it is shown here in full for you to review before the order step.
    currentCart = await read().catch(read);
    done();
    showVerifiedCart(currentCart);
  } catch (error) { done(); showError($("#verified-cart"), error, "Could not read your Swiggy cart."); }
}

function showVerifiedCart(cart: Cart): void {
  const status = $("#verified-cart");
  renderCart(status, cart);
  status.prepend(paragraph(cart.live ? "Read back from your Swiggy cart. This is what the order will contain." : "Mock cart read-back verified.", "ok"));
  status.hidden = false;
  const next = $<HTMLButtonElement>("#to-order");
  next.hidden = false; next.classList.add("keep-live");
  // The order waits until the cart and your chosen address agree.
  next.disabled = Boolean(cart.address_mismatch);
  next.title = cart.address_mismatch ? ADDRESS_FIRST : "";
  setProgress(steps.indexOf("review-card"));
}

$<HTMLButtonElement>("#preview-cart").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("#preview-cart");
  cartSelections = Array.from(selectedProducts.values()).map(({ retailer_product_id, quantity }) => ({ retailer_product_id, quantity }));
  if (cartSelections.length === 0) { showError($("#product-results"), new Error("Pick at least one product first."), ""); return; }
  const message = $("#cart-preview");
  renderCompare();
  $<HTMLButtonElement>("#approve-cart").hidden = true;
  $("#verified-cart").hidden = true; $("#to-order").hidden = true;
  message.hidden = false; message.textContent = isLive() ? "Reading your Swiggy cart…" : "Preparing the cart…";
  showStep($("#review-card"));
  const done = markBusy(button);
  try {
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/preview`, jsonBody({ selections: cartSelections }));
    renderCart(message, currentCart);
    const approve = $<HTMLButtonElement>("#approve-cart");
    approve.textContent = currentCart.live ? "Update my Swiggy cart" : "Approve mock cart update";
    approve.hidden = false; approve.disabled = false;
  } catch (error) { showError(message, error, "Could not prepare cart review."); }
  finally { done(); }
});

$<HTMLButtonElement>("#approve-cart").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("#approve-cart");
  const status = $("#verified-cart");
  const done = markBusy(button);
  try {
    await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/approve`, jsonBody({ selections: cartSelections, approved: true }));
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart`);
    done(); button.disabled = true;
    showVerifiedCart(currentCart);
    lockStep(3);
    lockStep(4);
    furthestStep = Math.max(furthestStep, 5);
    setProgress(4);
  } catch (error) { done(); status.hidden = false; showError(status, error, "Cart update failed."); }
});

$<HTMLButtonElement>("#to-order").addEventListener("click", () => { if (currentCart) void showOrderApproval(currentCart); });

// ---- Step 6: order, with a second confirmation before a real order
async function showOrderApproval(cart: Cart): Promise<void> {
  const live = Boolean(cart.live);
  const select = $<HTMLSelectElement>("#payment-method");
  const note = $("#payment-note");
  const address = $<HTMLTextAreaElement>("#address");
  showStep($("#order-card"));
  $("#order-approval-panel").classList.toggle("real", live);
  $("#real-order-banner").hidden = !live;
  $("#payment-label").textContent = live ? "Pay with (options Swiggy offers right now)" : "Mock payment method";
  $("#order-approval-text").textContent = live
    ? "I approve this exact Swiggy cart, amount, address and payment method. This places a real order."
    : "I approve this exact mock cart, amount, address and payment method";
  $("#approve-order").textContent = live ? `Place real order for ${money(cart.payable_amount)}` : "Approve mock order";
  $("#approve-order").classList.toggle("danger", live);
  if (live && cart.address_label && !address.value.trim()) address.value = cart.address_label;
  if (select.options.length === 0) {
    note.textContent = "Loading payment options…";
    try {
      const options = await apiRequest<PaymentOption[]>(`/api/v1/sessions/${sessionId}/payment-options`);
      for (const option of options) { const element = el("option", undefined, option.label); element.value = option.key; element.title = option.note ?? ""; select.append(element); }
      note.textContent = live
        ? (options.length ? "No card or UPI details are entered here. UPI opens Swiggy's own payment page." : "Swiggy offered no payment method for this cart.")
        : "Checkout is simulated. No payment details are collected and no retailer order is placed.";
    } catch (error) { showError(note, error, "Could not load payment options."); }
  }
  fillHandoffSummary(cart);
  setPayWhere(payWhere());
  updateOrderApprovalButton();
}

// ---- Pay here, or finish in the Swiggy app. The app path sends no checkout at all: the
// verified cart already sits in your Swiggy account, so you pay and place it there.
let handedOff = false;

function payWhere(): "here" | "app" {
  return document.querySelector<HTMLInputElement>('input[name="pay-where"]:checked')?.value === "app" ? "app" : "here";
}

function setPayWhere(where: "here" | "app"): void {
  $("#order-approval-panel").hidden = where !== "here";
  $("#app-handoff-panel").hidden = where !== "app";
  $("#after-handoff-note").hidden = !(where === "here" && handedOff);
}

function fillHandoffSummary(cart: Cart): void {
  const target = $("#handoff-summary");
  target.replaceChildren();
  const rows: [string, string][] = [
    ["Amount", money(cart.payable_amount)],
    ["Items", String(cart.items.reduce((sum, item) => sum + item.quantity, 0))],
    ["Deliver to", cart.address_label ?? "The address chosen in Swiggy"],
  ];
  for (const [label, value] of rows) target.append(el("dt", undefined, label), el("dd", undefined, value));
  $("#handoff-intro").textContent = cart.live
    ? "Your verified cart is already in your Swiggy account. Open the Swiggy app, check the cart, choose how to pay there and place the order."
    : "Simulated: the mock retailer has no app, so you can try this path but no order will ever appear.";
}

function resetHandoff(): void {
  handedOff = false;
  const here = document.querySelector<HTMLInputElement>('input[name="pay-where"][value="here"]');
  if (here) here.checked = true;
  $<HTMLButtonElement>("#handoff").hidden = false;
  $<HTMLButtonElement>("#handoff-check").hidden = true;
  $("#handoff-status").replaceChildren();
  setPayWhere("here");
}

for (const radio of Array.from(document.querySelectorAll<HTMLInputElement>('input[name="pay-where"]'))) {
  radio.addEventListener("change", () => setPayWhere(payWhere()));
}

$<HTMLButtonElement>("#handoff").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("#handoff");
  const status = $("#handoff-status");
  button.disabled = true; button.setAttribute("aria-busy", "true");
  status.textContent = "Reading your Swiggy cart once more…";
  try {
    const result = await apiRequest<Handoff>(`/api/v1/sessions/${sessionId}/handoff`, { method: "POST" });
    handedOff = true;
    button.hidden = true;
    $<HTMLButtonElement>("#handoff-check").hidden = false;
    fillHandoffSummary(result.cart);
    status.replaceChildren(paragraph(result.message), paragraph("When you've placed it, press Look for my order. It only reads your Swiggy orders."));
  } catch (error) {
    showError(status, error, "Could not hand the cart over.");
    button.disabled = false;
  } finally { button.removeAttribute("aria-busy"); }
});

$<HTMLButtonElement>("#handoff-check").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("#handoff-check");
  const status = $("#handoff-status");
  button.disabled = true; button.setAttribute("aria-busy", "true");
  try {
    const result = await apiRequest<HandoffCheck>(`/api/v1/sessions/${sessionId}/handoff/check`, { method: "POST" });
    if (result.found && result.order) {
      showResult(status, `Swiggy order ${result.order.order_id} placed in the app`, `${result.order.message ? `${result.order.message} ` : ""}Track it in the Swiggy app. This app sent no checkout.`);
      button.hidden = true;
      lockStep(5); applyLock(5);
    } else {
      status.replaceChildren(paragraph(result.message));
    }
  } catch (error) { showError(status, error, "Could not look for the order."); }
  finally { button.removeAttribute("aria-busy"); if (!button.hidden) button.disabled = false; }
});

function approvalRows(): [string, string][] {
  const address = $<HTMLTextAreaElement>("#address").value.trim();
  const select = $<HTMLSelectElement>("#payment-method");
  return currentCart ? [
    ["Amount", money(currentCart.payable_amount)],
    ["Items", String(currentCart.items.reduce((sum, item) => sum + item.quantity, 0))],
    ["Deliver to", address || "Not set"],
    ["Pay with", select.selectedOptions[0]?.textContent ?? "Not chosen"],
  ] : [];
}

function fillSummary(target: HTMLElement): void {
  target.replaceChildren();
  for (const [label, value] of approvalRows()) target.append(el("dt", undefined, label), el("dd", undefined, value));
}

function updateOrderApprovalButton(): void {
  const approved = $<HTMLInputElement>("#order-approval").checked;
  const address = $<HTMLTextAreaElement>("#address").value.trim();
  fillSummary($("#approval-summary"));
  if (lockedSteps.has(5)) return;
  $<HTMLButtonElement>("#approve-order").disabled = !currentCart || !approved || !$<HTMLSelectElement>("#payment-method").value || address.length < 8;
}

$<HTMLInputElement>("#order-approval").addEventListener("change", updateOrderApprovalButton);
$<HTMLTextAreaElement>("#address").addEventListener("input", updateOrderApprovalButton);
$<HTMLSelectElement>("#payment-method").addEventListener("change", updateOrderApprovalButton);

const confirmDialog = $<HTMLDialogElement>("#confirm-order");
$<HTMLButtonElement>("#confirm-cancel").addEventListener("click", () => confirmDialog.close("cancel"));
$<HTMLButtonElement>("#confirm-place").addEventListener("click", () => { confirmDialog.close("place"); void placeOrder(); });

$<HTMLButtonElement>("#approve-order").addEventListener("click", () => {
  if (!currentCart) return;
  if (!currentCart.live) { void placeOrder(); return; }
  // A real order asks twice: the tick box, then this dialog that repeats what you approve.
  fillSummary($("#confirm-summary"));
  $("#confirm-place").textContent = `Yes, pay ${money(currentCart.payable_amount)} and place it`;
  confirmDialog.showModal();
  $<HTMLButtonElement>("#confirm-cancel").focus();
});

async function placeOrder(): Promise<void> {
  if (!currentCart) return;
  const button = $<HTMLButtonElement>("#approve-order");
  const status = $("#order-status");
  const select = $<HTMLSelectElement>("#payment-method");
  const live = Boolean(currentCart.live);
  button.disabled = true; // one press, one checkout; the server never resends it either
  button.setAttribute("aria-busy", "true");
  status.textContent = live ? "Placing your order on Swiggy…" : "Placing the mock order…";
  try {
    const order = await apiRequest<Order>(`/api/v1/sessions/${sessionId}/order/approve`, jsonBody({
      cart_version: currentCart.cart_version, payable_amount: currentCart.payable_amount,
      delivery_address: $<HTMLTextAreaElement>("#address").value.trim(),
      payment_method: select.value,
      approved: true,
    }));
    button.removeAttribute("aria-busy");
    lockStep(5);
    const method = select.selectedOptions[0]?.textContent ?? select.value;
    if (order.status === "PENDING_PAYMENT" && order.payment) { showPendingPayment(order); return; }
    if (live) showResult(status, `Swiggy order ${order.order_id} placed`, `Status ${order.status}. Payment: ${method}.${order.message ? ` ${order.message}` : ""} Track it in the Swiggy app.`);
    else showResult(status, `Mock order ${order.order_id} placed`, `Status ${order.status}. Payment: ${method}. Delivery status: ${order.delivery_status}. No real order was placed.`);
  } catch (error) {
    button.removeAttribute("aria-busy");
    showError(status, error, "Order approval failed.");
    button.disabled = false;
  }
}

function showResult(target: HTMLElement, title: string, detail: string): void {
  const box = el("div", "result-box");
  box.append(el("h3", undefined, title), paragraph(detail));
  target.replaceChildren(box);
}

function safePaymentLink(url: string | null): string | null {
  if (!url) return null;
  return url.startsWith("https://") || url.startsWith("upi://") ? url : null;
}

function showPendingPayment(order: Order): void {
  const status = $("#order-status");
  const payment = order.payment!;
  status.replaceChildren(paragraph(`Swiggy order ${order.order_id} is waiting for payment. Pay on Swiggy's page, then this panel checks the status.`));
  const link = safePaymentLink(payment.bridge_url) ?? safePaymentLink(payment.upi_intent_url);
  if (link) {
    const anchor = el("a", "connect-link", payment.is_qr ? "Open Swiggy's payment page (QR code)" : "Open the UPI payment");
    anchor.href = link; anchor.target = "_blank"; anchor.rel = "noreferrer";
    status.append(anchor);
  }
  const progress = paragraph("Waiting for payment…"); progress.setAttribute("role", "status"); status.append(progress);
  const check = el("button", "secondary wide keep-live", "Check payment now"); check.type = "button"; status.append(check);
  const started = Date.now();
  let timer = 0;
  const poll = async (): Promise<void> => {
    window.clearTimeout(timer);
    try {
      const result = await apiRequest<PaymentStatus>(`/api/v1/sessions/${sessionId}/payment/status`, { method: "POST" });
      if (result.terminal) {
        if (result.status === "ORDER_CONFIRMED") showResult(status, `Paid. Swiggy order ${result.order_id} is confirmed`, "Track it in the Swiggy app.");
        else progress.textContent = `Payment did not go through (${result.status}). ${result.message ?? ""} Check the Swiggy app before trying again.`;
        check.hidden = true; return;
      }
      progress.textContent = result.message ?? "Still waiting for payment…";
    } catch (error) { showError(progress, error, "Could not check the payment."); }
    if (Date.now() - started < payment.max_poll_seconds * 1000) timer = window.setTimeout(poll, Math.max(3, payment.poll_interval_seconds) * 1000);
    else progress.textContent = "Stopped checking automatically. Press Check payment now, or look in the Swiggy app.";
  };
  check.addEventListener("click", () => { void poll(); });
  timer = window.setTimeout(poll, Math.max(3, payment.poll_interval_seconds) * 1000);
}

// In a wide tab the layout uses the room; in the side panel it stays one column.
const fitWidth = (): void => { document.body.classList.toggle("wide", window.innerWidth > 720); };
fitWidth();
window.addEventListener("resize", fitWidth);
