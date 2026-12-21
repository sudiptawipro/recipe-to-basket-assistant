type Ingredient = { name: string; quantity: string | number | null; unit: string | null; optional: boolean; preparation_note: string | null; source_text: string | null };
type Recipe = { title: string; servings: number; ingredients: Ingredient[]; instructions: string[]; source_url?: string | null };
type Session = { session_id: string; state: string; recipe: Recipe };
type Missing = { name: string; required_quantity: string | null; pantry_quantity_used: string; missing_quantity: string | null; unit: string | null; uncertain: boolean };
type PantryItem = { id: number; name: string; quantity: string; unit: string | null };
type Candidate = { retailer: string; retailer_product_id: string; ingredient_name: string; display_name: string; brand: string | null; pack_quantity: string; pack_unit: string; available: boolean; confidence: string; reason: string; unit_price: string };
type ProductResults = { ingredient_name: string; missing_quantity: string; unit: string; candidates: Candidate[] };
type Cart = { retailer: string; items: { product: Candidate; quantity: number; line_total: string }[]; payable_amount: string; cart_version: string };
type Order = { order_id: string; status: string; retailer: string; delivery_status: string };

const api = "http://127.0.0.1:8000";
const form = document.querySelector<HTMLFormElement>("#start-form")!;
const statusMessage = document.querySelector<HTMLElement>("#status")!;
const card = document.querySelector<HTMLElement>("#recipe-card")!;
let sessionId = "";
let cartSelections: { retailer_product_id: string; quantity: number }[] = [];
let currentCart: Cart | null = null;

const money = (value: string): string => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(Number(value));

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${api}${path}`, init);
  if (response.status === 204) return undefined as T;
  const payload = await response.json().catch(() => null) as unknown;
  if (!response.ok) throw new Error(errorDetail(payload, response.status));
  return payload as T;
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

function renderCart(target: HTMLElement, cart: Cart): void {
  target.replaceChildren();
  const heading = document.createElement("h3"); heading.textContent = "Exact cart contents"; target.append(heading);
  const list = document.createElement("ul");
  for (const item of cart.items) {
    const row = document.createElement("li");
    row.textContent = `${item.quantity} × ${item.product.brand ? `${item.product.brand} ` : ""}${item.product.display_name} (${item.product.pack_quantity} ${item.product.pack_unit}) — ${money(item.line_total)}`;
    list.append(row);
  }
  target.append(list);
  const total = document.createElement("p"); total.textContent = `Payable amount: ${money(cart.payable_amount)}`; target.append(total);
}

function showRecipe(recipe: Recipe): void {
  (document.querySelector<HTMLInputElement>("#title")!).value = recipe.title;
  (document.querySelector<HTMLTextAreaElement>("#ingredients")!).value = recipe.ingredients.map((item) => item.source_text ?? [item.quantity, item.unit, item.name].filter(Boolean).join(" ")).join("\n");
  (document.querySelector<HTMLTextAreaElement>("#instructions")!).value = recipe.instructions.join("\n");
  card.hidden = false;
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
  for (const item of items) {
    const row = document.createElement("div"); row.className = "pantry-row";
    const name = document.createElement("input"); name.value = item.name; name.setAttribute("aria-label", "Pantry ingredient");
    const quantity = document.createElement("input"); quantity.type = "number"; quantity.min = "0"; quantity.step = "any"; quantity.value = item.quantity; quantity.setAttribute("aria-label", "Pantry quantity");
    const unit = unitSelect(item.unit); unit.setAttribute("aria-label", "Pantry unit");
    const save = document.createElement("button"); save.type = "button"; save.className = "secondary"; save.textContent = "Save";
    save.addEventListener("click", async () => {
      try {
        await apiRequest(`/api/v1/pantry/${item.id}`, { ...jsonBody({ name: name.value, quantity: quantity.value, unit: unit.value }), method: "PUT" });
        await refreshPantry();
      } catch (error) { (document.querySelector<HTMLElement>("#pantry-results")!).textContent = error instanceof Error ? error.message : "Could not update pantry."; }
    });
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "secondary"; remove.textContent = "Remove";
    remove.addEventListener("click", async () => {
      try { await apiRequest(`/api/v1/pantry/${item.id}`, { method: "DELETE" }); await refreshPantry(); }
      catch (error) { (document.querySelector<HTMLElement>("#pantry-results")!).textContent = error instanceof Error ? error.message : "Could not remove pantry item."; }
    });
    const actions = document.createElement("div"); actions.className = "actions"; actions.append(save, remove);
    row.append(name, quantity, unit, actions); target.append(row);
  }
  if (items.length === 0) {
    const empty = document.createElement("p"); empty.className = "empty"; empty.textContent = "Your pantry is empty. Add anything you already have, or check the recipe straight away.";
    target.append(empty);
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const dish = (document.querySelector<HTMLTextAreaElement>("#dish")!).value.trim();
  const recipeUrl = (document.querySelector<HTMLInputElement>("#url")!).value.trim();
  statusMessage.textContent = "Creating recipe…";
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
    statusMessage.textContent = error instanceof Error ? error.message : "Could not reach the local API.";
  }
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
    await apiRequest(`/api/v1/sessions/${sessionId}/recipe/confirm`, jsonBody({ recipe }));
    message.textContent = "Recipe confirmed.";
    document.querySelector<HTMLElement>("#pantry-card")!.hidden = false;
    await refreshPantry();
  } catch (error) { message.textContent = error instanceof Error ? error.message : "Could not reach the local API."; }
});

document.querySelector<HTMLFormElement>("#pantry-form")!.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await apiRequest("/api/v1/pantry", jsonBody({
      name: (document.querySelector<HTMLInputElement>("#pantry-name")!).value,
      quantity: (document.querySelector<HTMLInputElement>("#pantry-quantity")!).value,
      unit: (document.querySelector<HTMLSelectElement>("#pantry-unit")!).value,
    }));
    (document.querySelector<HTMLFormElement>("#pantry-form")!).reset();
    await refreshPantry();
  } catch (error) { (document.querySelector<HTMLElement>("#pantry-results")!).textContent = error instanceof Error ? error.message : "Could not add pantry item."; }
});

document.querySelector<HTMLButtonElement>("#check-pantry")!.addEventListener("click", async () => {
  const pantryTarget = document.querySelector<HTMLElement>("#pantry-results")!;
  pantryTarget.replaceChildren();
  try {
    const missing = await apiRequest<Missing[]>(`/api/v1/sessions/${sessionId}/pantry/check`, { method: "POST" });
    for (const item of missing) {
      const line = document.createElement("p");
      line.textContent = item.uncertain ? `${item.name}: quantity or unit needs review.` : item.missing_quantity === "0" || Number(item.missing_quantity) <= 0 ? `${item.name}: covered by your pantry.` : `${item.name}: need ${item.missing_quantity} ${item.unit ?? "(unit unknown)"}.`;
      if (item.uncertain) line.className = "warning";
      pantryTarget.append(line);
    }
    document.querySelector<HTMLElement>("#shopping-card")!.hidden = false;
  } catch (error) { pantryTarget.textContent = error instanceof Error ? error.message : "Pantry check failed."; }
});

document.querySelector<HTMLButtonElement>("#search-products")!.addEventListener("click", async () => {
  const resultTarget = document.querySelector<HTMLElement>("#product-results")!;
  resultTarget.replaceChildren();
  document.querySelector<HTMLElement>("#cart-preview")!.hidden = true;
  document.querySelector<HTMLButtonElement>("#approve-cart")!.hidden = true;
  try {
    const retailer = (document.querySelector<HTMLSelectElement>("#retailer")!).value;
    await apiRequest(`/api/v1/sessions/${sessionId}/retailer`, jsonBody({ retailer }));
    const results = await apiRequest<ProductResults[]>(`/api/v1/sessions/${sessionId}/products/search`, { method: "POST" });
    for (const [index, item] of results.entries()) {
      const group = document.createElement("fieldset");
      const legend = document.createElement("legend"); legend.textContent = `${item.ingredient_name} — need ${item.missing_quantity} ${item.unit}`; group.append(legend);
      if (item.candidates.length === 0) {
        const unavailable = document.createElement("p"); unavailable.textContent = "No mock catalogue candidates found. This ingredient will stay unresolved."; unavailable.className = "warning"; group.append(unavailable);
      }
      for (const [choice, candidate] of item.candidates.entries()) {
        const label = document.createElement("label"); label.className = "candidate";
        const radio = document.createElement("input"); radio.type = "radio"; radio.name = `ingredient-${index}`; radio.value = candidate.retailer_product_id;
        const text = document.createTextNode(`${candidate.brand ? `${candidate.brand} ` : ""}${candidate.display_name} — ${candidate.pack_quantity} ${candidate.pack_unit} — ${money(candidate.unit_price)}`);
        const detail = document.createElement("small"); detail.textContent = `${candidate.reason} · match confidence ${candidate.confidence}`;
        const quantityLabel = document.createElement("small"); quantityLabel.textContent = "Number of packs";
        const quantity = document.createElement("input"); quantity.type = "number"; quantity.min = "1"; quantity.max = "50"; quantity.value = "1"; quantity.dataset.quantityFor = candidate.retailer_product_id;
        label.append(radio, text, detail, quantityLabel, quantity); group.append(label);
        if (choice === 0) radio.focus();
      }
      resultTarget.append(group);
    }
    (document.querySelector<HTMLButtonElement>("#preview-cart")!).hidden = false;
  } catch (error) {
    const message = document.createElement("p"); message.className = "warning"; message.textContent = error instanceof Error ? error.message : "Product search failed."; resultTarget.append(message);
  }
});

function selectionsFromReview(): { retailer_product_id: string; quantity: number }[] {
  const result: { retailer_product_id: string; quantity: number }[] = [];
  for (const group of Array.from(document.querySelectorAll<HTMLElement>("#product-results fieldset"))) {
    const chosen = group.querySelector<HTMLInputElement>('input[type="radio"]:checked');
    if (!chosen) continue;
    const quantity = group.querySelector<HTMLInputElement>(`input[data-quantity-for="${CSS.escape(chosen.value)}"]`);
    result.push({ retailer_product_id: chosen.value, quantity: Number(quantity?.value ?? "1") });
  }
  return result;
}

document.querySelector<HTMLButtonElement>("#preview-cart")!.addEventListener("click", async () => {
  const message = document.querySelector<HTMLElement>("#cart-preview")!;
  cartSelections = selectionsFromReview();
  if (cartSelections.length === 0) { message.hidden = false; message.textContent = "Choose at least one exact product and pack count first."; return; }
  try {
    currentCart = await apiRequest<Cart>(`/api/v1/sessions/${sessionId}/cart/preview`, jsonBody({ selections: cartSelections }));
    renderCart(message, currentCart);
    message.hidden = false;
    (document.querySelector<HTMLButtonElement>("#approve-cart")!).hidden = false;
  } catch (error) { message.hidden = false; message.textContent = error instanceof Error ? error.message : "Could not prepare cart review."; }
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
    const heading = document.createElement("p"); heading.textContent = "Mock cart read-back verified."; status.prepend(heading);
    status.hidden = false;
    (document.querySelector<HTMLElement>("#order-approval-panel")!).hidden = false;
    (document.querySelector<HTMLButtonElement>("#approve-cart")!).disabled = true;
    for (const input of Array.from(document.querySelectorAll<HTMLInputElement>("#product-results input"))) input.disabled = true;
    updateOrderApprovalButton();
  } catch (error) { status.hidden = false; status.textContent = error instanceof Error ? error.message : "Mock cart update failed."; }
});

function updateOrderApprovalButton(): void {
  const approved = (document.querySelector<HTMLInputElement>("#order-approval")!).checked;
  const address = (document.querySelector<HTMLTextAreaElement>("#address")!).value.trim();
  (document.querySelector<HTMLButtonElement>("#approve-order")!).disabled = !currentCart || !approved || address.length < 8;
}

document.querySelector<HTMLInputElement>("#order-approval")!.addEventListener("change", updateOrderApprovalButton);
document.querySelector<HTMLTextAreaElement>("#address")!.addEventListener("input", updateOrderApprovalButton);
document.querySelector<HTMLButtonElement>("#approve-order")!.addEventListener("click", async () => {
  if (!currentCart) return;
  const status = document.querySelector<HTMLElement>("#order-status")!;
  const deliveryAddress = (document.querySelector<HTMLTextAreaElement>("#address")!).value.trim();
  try {
    const order = await apiRequest<Order>(`/api/v1/sessions/${sessionId}/order/approve`, jsonBody({
      cart_version: currentCart.cart_version, payable_amount: currentCart.payable_amount,
      delivery_address: deliveryAddress, approved: true,
    }));
    status.textContent = `Mock order ${order.order_id}: ${order.status}. Delivery status: ${order.delivery_status}. No real order was placed.`;
  } catch (error) { status.textContent = error instanceof Error ? error.message : "Order approval failed."; }
});
