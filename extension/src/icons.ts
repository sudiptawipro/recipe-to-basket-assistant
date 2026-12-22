// Line icons for ingredients and steps, drawn on a 24 x 24 grid in the current text colour.
// Shared by the side panel and the Under the hood tab (plain scripts, one global scope).

const ICON_PATHS: Record<string, string> = {
  veg: "M7 21c-1.6-1.6-.8-6.4 2.6-9.8L14 7l3 3-4.2 4.4C9.4 17.8 8.6 22.6 7 21zM14 7l1.5-3M17 10l3-1.5M15.5 8.5l3.5-3.5",
  onion: "M12 4c-1 2-5 4-5 9a5 5 0 0 0 10 0c0-5-4-7-5-9zM12 4V2M10 21l2-2 2 2M9.5 11c.8 2.4.8 4.6 0 7M14.5 11c-.8 2.4-.8 4.6 0 7",
  herb: "M12 21V9M12 13c-3 0-5-2-5-5 3 0 5 2 5 5zM12 10c3 0 5-2 5-5-3 0-5 2-5 5zM12 17c-2.5 0-4-1.5-4-4 2.5 0 4 1.5 4 4zM12 16c2.5 0 4-1.5 4-4-2.5 0-4 1.5-4 4z",
  spice: "M8 7h8v2.5a2 2 0 0 0 1 1.7V19a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2v-7.8a2 2 0 0 0 1-1.7zM7.5 4h9v3h-9zM10 15h4",
  dairy: "M8 8l2-4h4l2 4v11a2 2 0 0 1-2 2h-4a2 2 0 0 1-2-2zM8 8h8M10 13h4",
  meat: "M15 9a5 5 0 1 0-6 6l-3 3a1.5 1.5 0 1 0 2 2l3-3a5 5 0 0 0 4-8zM13 7a3 3 0 0 1 3 3",
  egg: "M12 3c3.3 0 6 5 6 9.5A6 6 0 0 1 6 12.5C6 8 8.7 3 12 3z",
  grain: "M12 21V8M12 8c-1.5-1-2-3-1-5 1.5 1 2 3 1 5zM12 12c-2-.4-3.5-2-3.5-4 2 .4 3.5 2 3.5 4zM12 12c2-.4 3.5-2 3.5-4-2 .4-3.5 2-3.5 4zM12 16c-2-.4-3.5-2-3.5-4 2 .4 3.5 2 3.5 4zM12 16c2-.4 3.5-2 3.5-4-2 .4-3.5 2-3.5 4z",
  oil: "M10 3h4v3l1.5 2.5V19a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2V8.5L10 6zM8.5 12h7",
  nut: "M12 3c3 2 5 5 5 9a5 5 0 0 1-10 0c0-4 2-7 5-9zM12 7v12",
  fruit: "M12 7c-4-2-8 1-7 6 .8 4 3.5 8 7 6 3.5 2 6.2-2 7-6 1-5-3-8-7-6zM12 7c0-2 1-4 3-4",
  bowl: "M4 11h16a8 8 0 0 1-16 0zM9 21h6M8 7c0-1.5 1-2 1-3M12 7c0-1.5 1-2 1-3M16 7c0-1.5 1-2 1-3",
  pot: "M5 10h14v7a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM3 10h18M9 10V8a3 3 0 0 1 6 0v2",
  basket: "M5 10h14l-1.6 9a2 2 0 0 1-2 1.6H8.6a2 2 0 0 1-2-1.6zM9 10l3-6 3 6M10 14v3M14 14v3",
  check: "M5 12.5l4.5 4.5L19 7.5",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
};

const ICON_WORDS: [string, string[]][] = [
  ["onion", ["onion", "shallot", "spring onion", "garlic"]],
  ["herb", ["coriander", "cilantro", "mint", "basil", "parsley", "curry leaf", "curry leaves", "dill", "thyme", "rosemary", "methi", "fenugreek leaves", "bay"]],
  ["meat", ["chicken", "mutton", "lamb", "beef", "pork", "fish", "prawn", "shrimp", "keema", "mince", "bacon", "sausage"]],
  ["egg", ["egg"]],
  ["dairy", ["milk", "yogurt", "yoghurt", "curd", "cream", "butter", "ghee", "cheese", "paneer", "dahi"]],
  ["oil", ["oil", "vinegar", "sauce", "ketchup", "honey", "syrup", "stock", "water"]],
  ["nut", ["almond", "cashew", "peanut", "walnut", "pistachio", "coconut", "seeds"]],
  ["grain", ["rice", "flour", "atta", "maida", "bread", "naan", "roti", "pasta", "noodle", "oats", "dal", "lentil", "chickpea", "chana", "rajma", "bean", "semolina", "rava"]],
  ["spice", ["masala", "cumin", "jeera", "turmeric", "haldi", "powder", "cardamom", "clove", "cinnamon", "pepper", "salt", "sugar", "paprika", "chilli flakes", "nutmeg", "saffron", "star anise", "mustard", "asafoetida", "hing"]],
  ["fruit", ["lemon", "lime", "apple", "banana", "mango", "orange", "raisin", "date"]],
  ["veg", ["tomato", "potato", "carrot", "capsicum", "spinach", "palak", "cabbage", "cauliflower", "peas", "aubergine", "brinjal", "cucumber", "ginger", "chilli", "chili", "mushroom", "pumpkin", "beetroot", "okra", "bhindi", "zucchini", "broccoli", "corn", "lettuce"]],
];

function ingredientIconName(name: string): string {
  const text = name.toLocaleLowerCase();
  for (const [icon, words] of ICON_WORDS) {
    if (words.some((word) => text.includes(word))) return icon;
  }
  return "bowl";
}

function iconSvg(name: string, size = 20, label?: string): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("class", "icon");
  if (label) { svg.setAttribute("role", "img"); svg.setAttribute("aria-label", label); } else svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICON_PATHS[name] ?? ICON_PATHS.bowl);
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", "currentColor");
  path.setAttribute("stroke-width", "1.6");
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.append(path);
  return svg;
}

function ingredientIcon(name: string, size = 20): HTMLSpanElement {
  const span = document.createElement("span");
  span.className = `ing-icon ing-${ingredientIconName(name)}`;
  span.append(iconSvg(ingredientIconName(name), size));
  return span;
}
