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
  star: "M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20.5a7.5 7.5 0 0 1 15 0",
  server: "M4 5h16v5H4zM4 14h16v5H4zM8 7.5h.01M8 16.5h.01M12 7.5h5M12 16.5h5",
  shield: "M12 3l7.5 3v5.5c0 4.5-3.2 8.2-7.5 9.5-4.3-1.3-7.5-5-7.5-9.5V6zM9 12l2 2 4-4",
  chip: "M8 8h8v8H8zM5 10h3M5 14h3M16 10h3M16 14h3M10 5v3M14 5v3M10 16v3M14 16v3",
  store: "M4 9l1.5-5h13L20 9M4 9h16v2a2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0zM5.5 13v7h13v-7M10 20v-4h4v4",
  flag: "M6 21V4M6 4h11l-2 4 2 4H6",
  stop: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM8.5 8.5l7 7M15.5 8.5l-7 7",
  wrench: "M14.5 6.5a4 4 0 0 0-5.3 5.3L4 17l3 3 5.2-5.2a4 4 0 0 0 5.3-5.3l-2.6 2.6-2.4-.6-.6-2.4z",
  tool: "M5 7h14M5 12h14M5 17h9",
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

// Basics most Indian kitchens keep. They start marked "have enough" in the pantry check,
// and you can say you don't keep one; that choice is remembered on this computer.
const KITCHEN_BASICS: { label: string; names: string[] }[] = [
  { label: "salt", names: ["salt", "table salt", "sea salt"] },
  { label: "sugar", names: ["sugar", "white sugar", "caster sugar", "granulated sugar"] },
  { label: "cooking oil", names: ["oil", "cooking oil", "vegetable oil", "sunflower oil", "refined oil", "groundnut oil", "rapeseed oil"] },
  { label: "mustard oil", names: ["mustard oil"] },
  { label: "ghee", names: ["ghee", "clarified butter"] },
  { label: "turmeric", names: ["turmeric", "ground turmeric", "turmeric powder", "haldi"] },
  { label: "red chilli powder", names: ["chilli powder", "red chilli powder", "kashmiri chilli powder", "chili powder"] },
  { label: "cumin seeds", names: ["cumin", "cumin seeds", "cumin seed", "jeera", "ground cumin"] },
  { label: "mustard seeds", names: ["mustard seeds", "mustard seed", "black mustard seeds"] },
  { label: "coriander powder", names: ["coriander powder", "ground coriander"] },
  { label: "garam masala", names: ["garam masala"] },
  { label: "black pepper", names: ["black pepper", "pepper", "ground black pepper"] },
  { label: "asafoetida", names: ["asafoetida", "hing"] },
  { label: "tea", names: ["tea", "tea leaves"] },
  { label: "rice", names: ["rice", "basmati rice"] },
  { label: "wheat flour", names: ["atta", "wheat flour", "whole wheat flour", "chapati flour"] },
  { label: "water", names: ["water", "hot water", "cold water", "warm water", "boiling water"] },
];

function kitchenBasic(name: string): string | null {
  const text = name.trim().toLocaleLowerCase();
  for (const basic of KITCHEN_BASICS) if (basic.names.includes(text)) return basic.label;
  return null;
}
