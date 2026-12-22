type Ingredient = { name: string; quantity: string | number | null; unit: string | null; optional: boolean; preparation_note: string | null; source_text: string | null };
type Recipe = { title: string; servings: number; ingredients: Ingredient[]; instructions: string[]; source_url?: string | null };
type Session = { session_id: string; state: string; recipe: Recipe };
type Missing = { name: string; required_quantity: string | null; pantry_quantity_used: string; missing_quantity: string | null; unit: string | null; uncertain: boolean };
type PantryItem = { id: number; name: string; quantity: string; unit: string | null };
type Candidate = { retailer: string; retailer_product_id: string; retailer_variant_id?: string | null; ingredient_name: string; display_name: string; brand: string | null; pack_quantity: string; pack_unit: string; available: boolean; confidence: string; reason: string; unit_price: string; recommended_quantity?: number | null; estimated_total?: string | null };
type ProductResults = { ingredient_name: string; missing_quantity: string; unit: string; candidates: Candidate[]; pick_product_id?: string | null; pick_quantity?: number | null; pick_reason?: string | null; best_value_product_id?: string | null; best_value_note?: string | null; not_available?: boolean; hidden?: number; query?: string | null };
type Cart = {
  retailer: string; items: { product: Candidate; quantity: number; line_total: string }[]; payable_amount: string; cart_version: string;
  live?: boolean; estimated?: boolean; bill_lines?: { label: string; value: string }[]; notices?: string[]; replaces?: string[]; address_id?: string | null; address_label?: string | null;
};
type PaymentOption = { key: string; label: string; method: string; intent_app: string | null; qr: boolean; note: string | null };
type PendingPayment = { paas_id: string; transaction_id: string | null; upi_intent_url: string | null; bridge_url: string | null; is_qr: boolean; poll_interval_seconds: number; max_poll_seconds: number };
type Order = { order_id: string; status: string; retailer: string; delivery_status: string; payment?: PendingPayment | null; message?: string | null };
type PaymentStatus = { order_id: string; status: string; terminal: boolean; message: string | null };

const api = "http://127.0.0.1:8000";
const form = document.querySelector<HTMLFormElement>("#start-form")!;
const statusMessage = document.querySelector<HTMLElement>("#status")!;
const card = document.querySelector<HTMLElement>("#recipe-card")!;
let sessionId = "";
let recipeIngredients: Ingredient[] = [];
let cartSelections: { retailer_product_id: string; quantity: number }[] = [];
let currentCart: Cart | null = null;
let productGroups: ProductResults[] = [];
let activeProductIndex = 0;
const selectedProducts = new Map<number, { retailer_product_id: string; quantity: number }>();

const stepOrder = ["start-form", "recipe-card", "pantry-card", "shopping-card"];

function setProgress(index: number): void {
  const items = Array.from(document.querySelectorAll<HTMLElement>("#progress li"));
  items.forEach((item, i) => {
    item.classList.toggle("done", i < index);
    item.classList.toggle("current", i === index);
    if (i === index) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current");
  });
}

function showStep(step: HTMLElement): void {
  for (const card of Array.from(document.querySelectorAll<HTMLElement>("main > .card"))) {
    card.hidden = card !== step;
  }
  step.scrollTop = 0;
  setProgress(Math.max(0, stepOrder.indexOf(step.id)));
}

// Errors get their own box so they never read like ordinary progress text.
function showError(target: HTMLElement, error: unknown, fallback: string): void {
  const box = document.createElement("div");
  box.className = "error-box";
  box.setAttribute("role", "alert");
  box.textContent = error instanceof Error ? error.message : fallback;
  target.replaceChildren(box);
  target.hidden = false;
}

// While a request runs, the button that started it shows it is busy and can't be pressed twice.
function markBusy(button: HTMLButtonElement | null): () => void {
  if (!button) return () => undefined;
  const wasDisabled = button.disabled;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  return () => { button.removeAttribute("aria-busy"); button.disabled = wasDisabled; };
}

const money = (value: string): string => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(Number(value));

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const active = document.activeElement instanceof HTMLButtonElement ? document.activeElement : null;
  const done = markBusy(active);
  try {
    const response = await fetch(`${api}${path}`, init).catch(() => {
      throw new Error("Could not reach the local API. Is the backend running on port 8000?");
    });
    if (response.status === 204) return undefined as T;
    const payload = await response.json().catch(() => null) as unknown;
    if (!response.ok) throw new Error(errorDetail(payload, response.status));
    return payload as T;
  } finally { done(); }
}

// FastAPI sends a string for our own errors and a list of field errors for 422 validation.
function errorDetail(payload: unknown, status: number): string {
  const detail = (payload as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => (item as { msg?: string }).msg ?? "Invalid input").join("; ");
  }
  return `Request failed (${status})`;
}

function jsonBody(value: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) };
}

const isLive = (): boolean => (document.querySelector<HTMLSelectElement>("#retailer")!).value === "swiggy_instamart";

function paragraph(text: string, className?: string): HTMLParagraphElement {
  const element = document.createElement("p"); element.textContent = text; if (className) element.className = className; return element;
}

function renderCart(target: HTMLElement, cart: Cart): void {
  target.replaceChildren();
  const heading = document.createElement("h3");
  heading.textContent = cart.live ? (cart.estimated ? "Your Swiggy cart after the update" : "Your Swiggy cart now") : "Exact cart contents";
  target.append(heading);
  if (cart.replaces && cart.replaces.length) {
    target.append(paragraph(`Your Swiggy cart already has ${cart.replaces.join(", ")}. Approving replaces the whole cart with the items below.`, "warning"));
  }
  const list = document.createElement("ul");
  for (const item of cart.items) {
    const row = document.createElement("li");
    row.textContent = `${item.quantity} × ${item.product.brand ? `${item.product.brand} ` : ""}${item.product.display_name} (${item.product.pack_quantity} ${item.product.pack_unit}) — ${money(item.line_total)}`;
    list.append(row);
  }
  target.append(list);
  if (cart.bill_lines && cart.bill_lines.length) {
    const bill = document.createElement("dl"); bill.className = "bill";
    for (const line of cart.bill_lines) {
      const term = document.createElement("dt"); term.textContent = line.label;
      const value = document.createElement("dd"); value.textContent = line.value;
      bill.append(term, value);
    }
    target.append(bill);
  }
  const total = paragraph("", "total");
  const totalLabel = document.createElement("span"); totalLabel.textContent = cart.estimated ? "Estimated total" : "To pay";
  const totalValue = document.createElement("span"); totalValue.textContent = money(cart.payable_amount);
  total.replaceChildren(totalLabel, totalValue);
  target.append(total);
  if (cart.address_label) target.append(paragraph(`Delivering to: ${cart.address_label}`));
  for (const notice of cart.notices ?? []) target.append(paragraph(notice, "warning"));
}

function showRecipe(recipe: Recipe): void {
  (document.querySelector<HTMLInputElement>("#title")!).value = recipe.title;
  (document.querySelector<HTMLTextAreaElement>("#ingredients")!).value = recipe.ingredients.map((item) => item.source_text ?? [item.quantity, item.unit, item.name].filter(Boolean).join(" ")).join("\n");
  (document.querySelector<HTMLTextAreaElement>("#instructions")!).value = recipe.instructions.join("\n");
  showStep(card);
}

function unitSelect(value: string | null): HTMLSelectElement {
  const select = document.createElement("select");
  for (const unit of ["ml", "l", "g", "kg", "tsp", "tbsp", "piece", "clove"]) {
    const option = document.createElement("option"); option.value = unit; option.textContent = unit; select.append(option);
  }
  if (value && !Array.from(select.options).some((option) => option.value === value)) {
    const option = document.createElement("option"); option.value = value; option.textContent = value; select.append(option);
  }
  if (value) select.value = value;
  return select;
}

async function refreshPantry(): Promise<void> {
  const target = document.querySelector<HTMLElement>("#pantry-items")!;
  target.replaceChildren();
  const items = await apiRequest<PantryItem[]>("/api/v1/pantry");
  const recipeNames = new Set(recipeIngredients.map((ingredient) => ingredient.name.trim().toLocaleLowerCase()));
  const relevantItems = items.filter((item) => recipeNames.has(item.name.trim().toLocaleLowerCase()));
  for (const item of relevantItems) {
    const row = document.createElement("div"); row.className = "pantry-row";
    const name = document.createElement("input"); name.value = item.name; name.setAttribute("aria-label", "Pantry ingredient");
    const quantity = document.createElement("input"); quantity.type = "number"; quantity.min = "0"; quantity.step = "any"; quantity.value = item.quantity; quantity.setAttribute("aria-label", "Pantry quantity");
    const unit = unitSelect(item.unit); unit.setAttribute("aria-label", "Pantry unit");
    const save = document.createElement("button"); save.type = "button"; save.className = "secondary"; save.textContent = "Save";
    save.addEventListener("click", async () => {
      try {
        await apiRequest(`/api/v1/pantry/${item.id}`, { ...jsonBody({ name: name.value, quantity: quantity.value, unit: unit.value }), method: "PUT" });
        await refreshPantry();
      } catch (error) { showError((document.querySelector<HTMLElement>("#pantry-results")!), error, "Could not update pantry."); }
    });
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "secondary"; remove.textContent = "Remove";
    remove.addEventListener("click", async () => {
      try { await apiRequest(`/api/v1/pantry/${item.id}`, { method: "DELETE" }); await refreshPantry(); }
      catch (error) { showError((document.querySelector<HTMLElement>("#pantry-results")!), error, "Could not remove pantry item."); }
    });
    const actions = document.createElement("div"); actions.className = "actions"; actions.append(save, remove);
    row.append(name, quantity, unit, actions); target.append(row);
  }
  if (relevantItems.length === 0) {
    const empty = document.createElement("p"); empty.className = "empty"; empty.textContent = "No matching items saved yet. Add what you have, or choose “I have none of these”.";
    target.append(empty);
  }
}

function populateRecipeIngredientChoices(ingredients: Ingredient[]): void {
  recipeIngredients = ingredients;
  const select = document.querySelector<HTMLSelectElement>("#pantry-name")!;
  select.replaceChildren();
  const prompt = document.createElement("option"); prompt.value = ""; prompt.textContent = "Choose an ingredient"; select.append(prompt);
  for (const [index, ingredient] of ingredients.entries()) {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = ingredient.name;
    select.append(option);
  }
  select.value = "";
}

function showPantrySummary(items: Missing[]): void {
  const target = document.querySelector<HTMLElement>("#pantry-summary")!;
  target.replaceChildren();
  const covered = items.filter((item) => !item.uncertain && Number(item.missing_quantity ?? 0) <= 0).length;
  const missing = items.filter((item) => !item.uncertain && Number(item.missing_quantity ?? 0) > 0).length;
  const uncertain = items.filter((item) => item.uncertain).length;
  const heading = document.createElement("h3");
  heading.textContent = `${covered} of ${items.length} ingredients covered`;
  const detail = document.createElement("p"); detail.className = "summary-counts";
  detail.textContent = `${missing} to buy${uncertain ? ` · ${uncertain} need a quantity check` : ""}`;
  const details = document.createElement("details"); details.className = "ingredient-breakdown";
  const summary = document.createElement("summary"); summary.textContent = "See ingredient breakdown";
  const list = document.createElement("div"); list.className = "ingredient-status-list";
  for (const item of items) {
    const row = document.createElement("div"); row.className = "ingredient-status";
    const isCovered = !item.uncertain && Number(item.missing_quantity ?? 0) <= 0;
    row.classList.add(item.uncertain ? "needs-review" : isCovered ? "covered" : "to-buy");
    const name = document.createElement("strong"); name.textContent = item.name;
    const amount = document.createElement("span");
    amount.textContent = item.uncertain ? "Check amount" : isCovered ? "In your pantry" : `Need ${item.missing_quantity} ${item.unit ?? ""}`.trim();
    row.append(name, amount); list.append(row);
  }
  details.append(summary, list);
  target.append(heading, detail, details); target.hidden = false;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const dish = (document.querySelector<HTMLTextAreaElement>("#dish")!).value.trim();
  const recipeUrl = (document.querySelector<HTMLInputElement>("#url")!).value.trim();
  statusMessage.textContent = "Creating recipe…";
  const done = markBusy(form.querySelector<HTMLButtonElement>("button[type=submit]"));
  try {
    const response = await fetch(`${api}/api/v1/sessions`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...(dish ? { dish } : { recipe_url: recipeUrl }), servings: Number((document.querySelector<HTMLInputElement>("#servings")!).value) }),
    });
    const payload = await response.json().catch(() => null) as Session | null;
    if (!response.ok || !payload || !("recipe" in payload)) throw new Error(errorDetail(payload, response.status));
    sessionId = payload.session_id;
    showRecipe(payload.recipe);
    statusMessage.textContent = "Review and edit the recipe below.";
  } catch (error) {
    showError(statusMessage, error, "Could not reach the local API.");
  } finally { done(); }
});

document.querySelector<HTMLButtonElement>("#confirm")!.addEventListener("click", async () => {
  const recipe: Recipe = {
    title: (document.querySelector<HTMLInputElement>("#title")!).value.trim(),
    servings: Number((document.querySelector<HTMLInputElement>("#servings")!).value),
    ingredients: (document.querySelector<HTMLTextAreaElement>("#ingredients")!).value.split("\n").filter(Boolean).map((source_text) => ({ name: source_text, quantity: null, unit: null, optional: false, preparation_note: null, source_text })),
    instructions: (document.querySelector<HTMLTextAreaElement>("#instructions")!).value.split("\n").filter(Boolean),
  };
  const message = document.querySelector<HTMLElement>("#confirmed")!;
  try {
    const confirmedSession = await apiRequest<Session>(`/api/v1/sessions/${sessionId}/recipe/confirm`, jsonBody({ recipe }));
    populateRecipeIngredientChoices(confirmedSession.recipe.ingredients);
    message.textContent = "Recipe confirmed.";
    showStep(document.querySelector<HTMLElement>("#pantry-card")!);
    await refreshPantry();
  } catch (error) { showError(message, error, "Could not reach the local API."); }
});

document.querySelector<HTMLFormElement>("#pantry-form")!.addEventListener("submit", async (event) => {
  event.preventDefault();
  const selected = document.querySelector<HTMLSelectElement>("#pantry-name")!;
  const ingredient = recipeIngredients[Number(selected.value)];
  if (!ingredient) return;
  try {
    await apiRequest("/api/v1/pantry", jsonBody({
      name: ingredient.name,
      quantity: (document.querySelector<HTMLInputElement>("#pantry-quantity")!).value,
      unit: (document.querySelector<HTMLSelectElement>("#pantry-unit")!).value,
    }));
    (document.querySelector<HTMLFormElement>("#pantry-form")!).reset();
    await refreshPantry();
  } catch (error) { showError((document.querySelector<HTMLElement>("#pantry-results")!), error, "Could not add pantry item."); }
});

document.querySelector<HTMLSelectElement>("#pantry-name")!.addEventListener("change", (event) => {
  const select = event.currentTarget as HTMLSelectElement;
  if (!select.value) return;
  const ingredient = recipeIngredients[Number(select.value)];
  if (!ingredient) return;
  const unit = document.querySelector<HTMLSelectElement>("#pantry-unit")!;
  if (ingredient.unit && Array.from(unit.options).some((option) => option.value === ingredient.unit)) unit.value = ingredient.unit;
});

async function checkPantry(assumeNone: boolean): Promise<void> {
  const pantryTarget = document.querySelector<HTMLElement>("#pantry-results")!;
  pantryTarget.textContent = "Checking recipe ingredients…";
  try {
    const missing = await apiRequest<Missing[]>(`/api/v1/sessions/${sessionId}/pantry/check`, jsonBody({ assume_none: assumeNone }));
    showPantrySummary(missing);
    showStep(document.querySelector<HTMLElement>("#shopping-card")!);
  } catch (error) { showError(pantryTarget, error, "Pantry check failed."); }
}

document.querySelector<HTMLButtonElement>("#check-pantry")!.addEventListener("click", () => checkPantry(false));
document.querySelector<HTMLButtonElement>("#check-none")!.addEventListener("click", () => checkPantry(true));

document.querySelector<HTMLButtonElement>("#search-products")!.addEventListener("click", async () => {
  const resultTarget = document.querySelector<HTMLElement>("#product-results")!;
  resultTarget.replaceChildren();
  selectedProducts.clear();
  productGroups = [];
  activeProductIndex = 0;
  document.querySelector<HTMLElement>("#cart-preview")!.hidden = true;
  document.querySelector<HTMLButtonElement>("#approve-cart")!.hidden = true;
  try {
    const retailer = (document.querySelector<HTMLSelectElement>("#retailer")!).value;
    await apiRequest(`/api/v1/sessions/${sessionId}/retailer`, jsonBody({ retailer }));
    const address_id = retailer === "swiggy_instamart" ? (document.querySelector<HTMLSelectElement>("#swiggy-address")!).value : null;
    productGroups = await apiRequest<ProductResults[]>(`/api/v1/sessions/${sessionId}/products/search`, jsonBody({ address_id }));
    // The agent's suggestions start selected; the person can change any of them.
    productGroups.forEach((group, index) => {
      if (group.pick_product_id) selectedProducts.set(index, { retailer_product_id: group.pick_product_id, quantity: group.pick_quantity ?? 1 });
    });
    renderProductGroup();
  } catch (error) {
    showError(resultTarget, error, "Product search failed.");
  }
});

function renderProductGroup(): void {
  const target = document.querySelector<HTMLElement>("#product-results")!;
  target.replaceChildren();
  const pager = document.querySelector<HTMLElement>("#product-pager")!;
  const preview = document.querySelector<HTMLButtonElement>("#preview-cart")!;
  if (productGroups.length === 0) {
    const empty = document.createElement("p"); empty.className = "empty"; empty.textContent = "Nothing is missing from the pantry."; target.append(empty);
    pager.hidden = true; preview.hidden = true; return;
  }
  const item = productGroups[activeProductIndex];
  const group = document.createElement("fieldset");
  const legend = document.createElement("legend"); legend.textContent = `${item.ingredient_name} · need ${item.missing_quantity} ${item.unit}`; group.append(legend);
  if (item.candidates.length === 0) {
    const unavailable = document.createElement("p"); const dropped = item.hidden ? ` ${item.hidden} result${item.hidden === 1 ? "" : "s"} did not match and ${item.hidden === 1 ? "was" : "were"} hidden.` : ""; unavailable.textContent = isLive() ? `Not available on Swiggy here.${dropped} You can skip it.` : `Not in the mock catalogue.${dropped}`; unavailable.className = "warning"; group.append(unavailable);
  }
  for (const candidate of item.candidates) {
    const label = document.createElement("label"); label.className = "candidate";
    const radio = document.createElement("input"); radio.type = "radio"; radio.name = `ingredient-${activeProductIndex}`; radio.value = candidate.retailer_product_id;
    const saved = selectedProducts.get(activeProductIndex);
    radio.checked = saved?.retailer_product_id === candidate.retailer_product_id;
    const text = document.createTextNode(`${candidate.brand ? `${candidate.brand} ` : ""}${candidate.display_name} — ${candidate.pack_quantity} ${candidate.pack_unit} — ${money(candidate.unit_price)}`);
    const detail = document.createElement("small"); detail.textContent = candidate.reason;
    const quantityLabel = document.createElement("small"); quantityLabel.textContent = "Number of packs";
    const quantity = document.createElement("input"); quantity.type = "number"; quantity.min = "1"; quantity.max = "50"; quantity.value = saved?.retailer_product_id === candidate.retailer_product_id ? String(saved.quantity) : String(candidate.recommended_quantity ?? 1);
    if (candidate.estimated_total) detail.textContent += ` · suggested ${candidate.recommended_quantity} pack${candidate.recommended_quantity === 1 ? "" : "s"}, about ${money(candidate.estimated_total)} total`;
    radio.addEventListener("change", () => { selectedProducts.set(activeProductIndex, { retailer_product_id: candidate.retailer_product_id, quantity: Number(quantity.value) }); });
    quantity.addEventListener("input", () => { if (radio.checked) selectedProducts.set(activeProductIndex, { retailer_product_id: candidate.retailer_product_id, quantity: Number(quantity.value) }); });
    const badges: HTMLElement[] = [];
    if (item.pick_product_id === candidate.retailer_product_id) {
      label.classList.add("picked");
      const pick = document.createElement("small"); pick.className = "agent-pick";
      pick.textContent = `Agent's pick: ${item.pick_reason ?? "best match"}`;
      badges.push(pick);
    }
    if (item.best_value_product_id === candidate.retailer_product_id && item.best_value_note) {
      const value = document.createElement("small"); value.className = "agent-pick";
      value.textContent = `Best value: ${item.best_value_note}`;
      badges.push(value);
    }
    label.append(radio, text, ...badges, detail, quantityLabel, quantity);
    group.append(label);
  }
  target.append(group);
  pager.hidden = false;
  document.querySelector<HTMLElement>("#product-position")!.textContent = `Ingredient ${activeProductIndex + 1} of ${productGroups.length}`;
  document.querySelector<HTMLButtonElement>("#product-prev")!.disabled = activeProductIndex === 0;
  document.querySelector<HTMLButtonElement>("#product-next")!.hidden = activeProductIndex === productGroups.length - 1;
  preview.hidden = activeProductIndex !== productGroups.length - 1;
}

document.querySelector<HTMLButtonElement>("#product-prev")!.addEventListener("click", () => { activeProductIndex--; renderProductGroup(); });
document.querySelector<HTMLButtonElement>("#product-next")!.addEventListener("click", () => { activeProductIndex++; renderProductGroup(); });

async function refreshSwiggyAddresses(): Promise<void> {
  const status = document.querySelector<HTMLElement>("#swiggy-status")!;
  const addressSelect = document.querySelector<HTMLSelectElement>("#swiggy-address")!;
  status.textContent = "Checking Swiggy connection…";
  try {
    const connection = await apiRequest<{ connected: boolean }>("/api/v1/retailers/swiggy/status");
    if (!connection.connected) { status.textContent = "Connect your Swiggy account in the new tab first."; return; }
    const addresses = await apiRequest<{ id: string; label: string }[]>("/api/v1/retailers/swiggy/addresses");
    addressSelect.replaceChildren();
    for (const address of addresses) {
      const option = document.createElement("option"); option.value = address.id; option.textContent = address.label; addressSelect.append(option);
    }
    status.textContent = addresses.length ? `${addresses.length} saved address${addresses.length === 1 ? "" : "es"} loaded from Swiggy.` : "No saved Swiggy addresses found.";
  } catch (error) { showError(status, error, "Could not load Swiggy addresses."); }
}

document.querySelector<HTMLButtonElement>("#refresh-swiggy-addresses")!.addEventListener("click", refreshSwiggyAddresses);
document.querySelector<HTMLSelectElement>("#retailer")!.addEventListener("change", (event) => {
  const swiggy = (event.currentTarget as HTMLSelectElement).value === "swiggy_instamart";
  document.querySelector<HTMLElement>("#swiggy-connect-panel")!.hidden = !swiggy;
  document.querySelector<HTMLElement>("#retailer-mode")!.classList.toggle("live", swiggy);
  document.querySelector<HTMLElement>("#retailer-mode")!.textContent = swiggy
    ? "Swiggy uses your real account. Nothing in your Swiggy cart or orders changes until you approve that step."
    : "Zepto catalogue, cart and order remain mock-only.";
});

function selectionsFromReview(): { retailer_product_id: string; quantity: number }[] {
  return Array.from(selectedProducts.values());
}

document.querySelector<HTMLButtonElement>("#preview-cart")!.addEventListener("click", async () => {
  const message = document.querySelector<HTMLElement>("#cart-preview")!;
  cartSelections = selectionsFromReview();
  if (cartSelections.length === 0) { message.hidden = false; message.textContent = "Choose at least one exact product and pack count first."; return; }
  try {
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/preview`, jsonBody({ selections: cartSelections }));
    renderCart(message, currentCart);
    message.hidden = false;
    const approve = document.querySelector<HTMLButtonElement>("#approve-cart")!;
    approve.textContent = currentCart.live ? "Update my Swiggy cart" : "Approve mock cart update";
    approve.hidden = false;
  } catch (error) { message.hidden = false; showError(message, error, "Could not prepare cart review."); }
});

document.querySelector<HTMLElement>("#product-results")!.addEventListener("change", () => {
  (document.querySelector<HTMLElement>("#cart-preview")!).hidden = true;
  (document.querySelector<HTMLButtonElement>("#approve-cart")!).hidden = true;
});

document.querySelector<HTMLButtonElement>("#approve-cart")!.addEventListener("click", async () => {
  const status = document.querySelector<HTMLElement>("#verified-cart")!;
  try {
    await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/approve`, jsonBody({ selections: cartSelections, approved: true }));
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart`);
    renderCart(status, currentCart);
    status.prepend(paragraph(currentCart.live ? "Read back from your Swiggy cart. Check it before you approve the order." : "Mock cart read-back verified."));
    status.hidden = false;
    (document.querySelector<HTMLButtonElement>("#approve-cart")!).disabled = true;
    for (const input of Array.from(document.querySelectorAll<HTMLInputElement>("#product-results input"))) input.disabled = true;
    await showOrderApproval(currentCart);
  } catch (error) { status.hidden = false; showError(status, error, "Cart update failed."); }
});

async function showOrderApproval(cart: Cart): Promise<void> {
  const live = Boolean(cart.live);
  const select = document.querySelector<HTMLSelectElement>("#payment-method")!;
  const note = document.querySelector<HTMLElement>("#payment-note")!;
  const address = document.querySelector<HTMLTextAreaElement>("#address")!;
  document.querySelector<HTMLElement>("#payment-label")!.textContent = live ? "Pay with (options Swiggy offers right now)" : "Mock payment method";
  document.querySelector<HTMLElement>("#order-approval-text")!.textContent = live
    ? "I approve this exact Swiggy cart, amount, address and payment method. This places a real order."
    : "I approve this exact mock cart, amount, address and payment method";
  (document.querySelector<HTMLButtonElement>("#approve-order")!).textContent = live ? "Place order on Swiggy" : "Approve mock order";
  if (live && cart.address_label && !address.value.trim()) address.value = cart.address_label;
  select.replaceChildren();
  try {
    const options = await apiRequest<PaymentOption[]>(`/api/v1/sessions/${sessionId}/payment-options`);
    for (const option of options) {
      const element = document.createElement("option"); element.value = option.key; element.textContent = option.label; element.title = option.note ?? ""; select.append(element);
    }
    note.textContent = live
      ? (options.length ? "No card or UPI details are entered here. UPI opens Swiggy's own payment page." : "Swiggy offered no payment method for this cart.")
      : "Checkout is simulated. No payment details are collected and no retailer order is placed.";
  } catch (error) { showError(note, error, "Could not load payment options."); }
  (document.querySelector<HTMLElement>("#order-approval-panel")!).hidden = false;
  setProgress(4);
  updateOrderApprovalButton();
  document.querySelector<HTMLElement>("#order-approval-panel")!.scrollIntoView({ block: "start", behavior: "smooth" });
}

function showResult(target: HTMLElement, title: string, detail: string): void {
  const box = document.createElement("div"); box.className = "result-box";
  const heading = document.createElement("h3"); heading.textContent = title;
  box.append(heading, paragraph(detail));
  target.replaceChildren(box);
}

function updateOrderApprovalButton(): void {
  const approved = (document.querySelector<HTMLInputElement>("#order-approval")!).checked;
  const address = (document.querySelector<HTMLTextAreaElement>("#address")!).value.trim();
  const select = document.querySelector<HTMLSelectElement>("#payment-method")!;
  const payment = select.value;
  const summary = document.querySelector<HTMLElement>("#approval-summary")!;
  summary.replaceChildren();
  if (currentCart) {
    const rows: [string, string][] = [
      ["Amount", money(currentCart.payable_amount)],
      ["Items", String(currentCart.items.reduce((sum, item) => sum + item.quantity, 0))],
      ["Deliver to", address || "Not set"],
      ["Pay with", select.selectedOptions[0]?.textContent ?? "Not chosen"],
    ];
    for (const [label, value] of rows) {
      const term = document.createElement("dt"); term.textContent = label;
      const detail = document.createElement("dd"); detail.textContent = value;
      summary.append(term, detail);
    }
  }
  (document.querySelector<HTMLButtonElement>("#approve-order")!).disabled = !currentCart || !approved || !payment || address.length < 8;
}

document.querySelector<HTMLInputElement>("#order-approval")!.addEventListener("change", updateOrderApprovalButton);
document.querySelector<HTMLTextAreaElement>("#address")!.addEventListener("input", updateOrderApprovalButton);
document.querySelector<HTMLSelectElement>("#payment-method")!.addEventListener("change", updateOrderApprovalButton);
document.querySelector<HTMLButtonElement>("#approve-order")!.addEventListener("click", async () => {
  if (!currentCart) return;
  const button = document.querySelector<HTMLButtonElement>("#approve-order")!;
  const status = document.querySelector<HTMLElement>("#order-status")!;
  const select = document.querySelector<HTMLSelectElement>("#payment-method")!;
  const live = Boolean(currentCart.live);
  button.disabled = true; // one press, one checkout; the server never resends it either
  status.textContent = live ? "Placing your order on Swiggy…" : "Placing the mock order…";
  try {
    const order = await apiRequest<Order>(`/api/v1/sessions/${sessionId}/order/approve`, jsonBody({
      cart_version: currentCart.cart_version, payable_amount: currentCart.payable_amount,
      delivery_address: (document.querySelector<HTMLTextAreaElement>("#address")!).value.trim(),
      payment_method: select.value,
      approved: true,
    }));
    const method = select.selectedOptions[0]?.textContent ?? select.value;
    if (order.status === "PENDING_PAYMENT" && order.payment) { showPendingPayment(order); return; }
    if (live) showResult(status, `Swiggy order ${order.order_id} placed`, `Status ${order.status}. Payment: ${method}.${order.message ? ` ${order.message}` : ""} Track it in the Swiggy app.`);
    else showResult(status, `Mock order ${order.order_id} placed`, `Status ${order.status}. Payment: ${method}. Delivery status: ${order.delivery_status}. No real order was placed.`);
    setProgress(5);
  } catch (error) {
    showError(status, error, "Order approval failed.");
    button.disabled = false;
  }
});

function safePaymentLink(url: string | null): string | null {
  if (!url) return null;
  return url.startsWith("https://") || url.startsWith("upi://") ? url : null;
}

function showPendingPayment(order: Order): void {
  const status = document.querySelector<HTMLElement>("#order-status")!;
  const payment = order.payment!;
  status.replaceChildren(paragraph(`Swiggy order ${order.order_id} is waiting for payment. Pay on Swiggy's page, then this panel checks the status.`));
  const link = safePaymentLink(payment.bridge_url) ?? safePaymentLink(payment.upi_intent_url);
  if (link) {
    const anchor = document.createElement("a"); anchor.className = "connect-link"; anchor.href = link; anchor.target = "_blank"; anchor.rel = "noreferrer";
    anchor.textContent = payment.is_qr ? "Open Swiggy's payment page (QR code)" : "Open the UPI payment";
    status.append(anchor);
  }
  const progress = paragraph("Waiting for payment…"); progress.setAttribute("role", "status"); status.append(progress);
  const check = document.createElement("button"); check.type = "button"; check.className = "secondary wide"; check.textContent = "Check payment now"; status.append(check);
  const started = Date.now();
  let timer = 0;
  const poll = async (): Promise<void> => {
    window.clearTimeout(timer);
    try {
      const result = await apiRequest<PaymentStatus>(`/api/v1/sessions/${sessionId}/payment/status`, { method: "POST" });
      if (result.terminal) {
        if (result.status === "ORDER_CONFIRMED") { showResult(status, `Paid. Swiggy order ${result.order_id} is confirmed`, "Track it in the Swiggy app."); setProgress(5); }
        else progress.textContent = `Payment did not go through (${result.status}). ${result.message ?? ""} Check the Swiggy app before trying again.`;
        check.hidden = true; return;
      }
      progress.textContent = result.message ?? "Still waiting for payment…";
    } catch (error) { showError(progress, error, "Could not check the payment."); }
    if (Date.now() - started < payment.max_poll_seconds * 1000) {
      timer = window.setTimeout(poll, Math.max(3, payment.poll_interval_seconds) * 1000);
    } else {
      progress.textContent = "Stopped checking automatically. Press Check payment now, or look in the Swiggy app.";
    }
  };
  check.addEventListener("click", () => { void poll(); });
  timer = window.setTimeout(poll, Math.max(3, payment.poll_interval_seconds) * 1000);
}
