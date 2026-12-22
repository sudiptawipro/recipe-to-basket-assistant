// Fills the sample recipe page's lists from its own schema.org data, so the page and the
// data the side panel clips can never disagree.
(() => {
  const block = document.querySelector('script[type="application/ld+json"]');
  if (!block?.textContent) return;
  const recipe = JSON.parse(block.textContent) as { recipeIngredient: string[]; recipeInstructions: { text: string }[] };
  const fill = (id: string, items: string[]): void => {
    const list = document.getElementById(id);
    for (const text of items) { const li = document.createElement("li"); li.textContent = text; list?.append(li); }
  };
  fill("ingredients", recipe.recipeIngredient);
  fill("method", recipe.recipeInstructions.map((step) => step.text));
})();
