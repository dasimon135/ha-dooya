// Runs the shipped card under Node with a small DOM whose nodes have an identity.
//
// Usage: node card_dom_harness.js '<scenario json>'
// Scenario: { config, states: [state, state, ...], entities?, watch: [selector, ...],
//             slide?: true }
// Each state is given to the card in turn. `watch` names elements by a class
// (".curtain") or a data attribute ("[data-slider]"); for each, the answer says
// whether the element on screen after the last state is the very one that was
// there after the first. `slide` drags the slider to 33 between the two.
// Prints: { kept: { selector: bool }, html, slider, scans }
//   html   - the body after the last state
//   slider - the slider's value property after the last state
//   scans  - how many times the entity registry was enumerated
//
// card_harness.js has no nodes, only strings, which is all the other card tests
// need. This one exists to tell "the element was updated" from "the element was
// thrown away and built again", which a string cannot.

"use strict";

const fs = require("fs");
const path = require("path");

const VOID = new Set(["input", "rect", "circle", "line", "path", "polygon"]);

class Node {
  constructor(nodeType, nodeName) {
    this.nodeType = nodeType;
    this.nodeName = nodeName;
    this.childNodes = [];
    this.parentNode = null;
    this.nodeValue = null;
    this.attrs = new Map();
    this.listeners = {};
    this.dataset = {};
    this.classList = { toggle: () => {}, add: () => {}, remove: () => {} };
  }
  appendChild(child) {
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.childNodes = [];
    nodes.forEach((n) => this.appendChild(n));
  }
  replaceWith(node) {
    const siblings = this.parentNode.childNodes;
    node.parentNode = this.parentNode;
    siblings[siblings.indexOf(this)] = node;
  }
  getAttributeNames() { return [...this.attrs.keys()]; }
  hasAttribute(name) { return this.attrs.has(name); }
  getAttribute(name) { return this.attrs.has(name) ? this.attrs.get(name) : null; }
  setAttribute(name, value) { this.attrs.set(name, String(value)); }
  removeAttribute(name) { this.attrs.delete(name); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener() {}
  dispatchEvent() { return true; }
  attachShadow() { this.shadowRoot = new Node(11, "#shadow"); return this.shadowRoot; }
  get content() { return this.nodeName === "TEMPLATE" ? this : undefined; }
  set innerHTML(html) { this.replaceChildren(...parse(html)); }
  get innerHTML() { return this.childNodes.map(serialize).join(""); }
  set className(value) { this.setAttribute("class", value); }
  set textContent(value) { this.replaceChildren(text(value)); }
  find(selector) {
    for (const child of this.childNodes) {
      if (child.nodeType !== 1) continue;
      const hit = selector.startsWith(".")
        ? (child.getAttribute("class") || "").split(/\s+/).includes(selector.slice(1))
        : child.hasAttribute(selector.slice(1, -1));
      const found = hit ? child : child.find(selector);
      if (found) return found;
    }
    return null;
  }
}

function text(value) {
  const node = new Node(3, "#text");
  node.nodeValue = value;
  return node;
}

// Enough of an HTML parser for what the card writes: double-quoted or bare
// attributes, void and self-closed elements, no comments, no entities decoded.
function parse(html) {
  const root = new Node(11, "#fragment");
  let current = root;
  const token = /<\/([\w-]+)>|<([\w-]+)((?:\s+[\w-]+(?:="[^"]*")?)*)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = token.exec(html))) {
    if (m[1]) {
      current = current.parentNode;
    } else if (m[2]) {
      const el = new Node(1, m[2].toUpperCase());
      for (const a of m[3].matchAll(/([\w-]+)(?:="([^"]*)")?/g)) el.setAttribute(a[1], a[2] || "");
      current.appendChild(el);
      if (!m[4] && !VOID.has(m[2])) current = el;
    } else {
      current.appendChild(text(m[5]));
    }
  }
  return root.childNodes;
}

function serialize(node) {
  if (node.nodeType === 3) return node.nodeValue;
  const tag = node.nodeName.toLowerCase();
  const attrs = [...node.attrs].map(([k, v]) => ` ${k}="${v}"`).join("");
  return VOID.has(tag) ? `<${tag}${attrs}/>` : `<${tag}${attrs}>${node.innerHTML}</${tag}>`;
}

const registry = {};
global.HTMLElement = class extends Node { constructor() { super(1, "CARD"); } };
global.customElements = {
  get: (name) => registry[name],
  define: (name, cls) => { registry[name] = cls; },
};
global.document = {
  createElement: (tag) => new Node(1, tag.toUpperCase()),
  querySelectorAll: () => [],
  body: new Node(1, "BODY"),
};
global.window = global;
global.console = { ...console, info: () => {} };

const cardFile = path.join(
  __dirname, "..", "custom_components", "dooya_rf", "frontend", "dooya-cover-card.js"
);
// eslint-disable-next-line no-eval
(0, eval)(fs.readFileSync(cardFile, "utf8"));

const scenario = JSON.parse(process.argv[2]);
const entity = scenario.config.entity;
let scans = 0;
// One registry object for the whole run, as in Home Assistant, where it is only
// replaced when the registry itself changes.
const entities = new Proxy(
  { [entity]: { platform: "dooya_rf", device_id: "dev1" }, ...(scenario.entities || {}) },
  { ownKeys: (target) => { scans += 1; return Reflect.ownKeys(target); } }
);

const card = new registry["dooya-cover-card"]();
card.setConfig(scenario.config);
const give = (state) => {
  card.hass = {
    language: "en",
    states: { [entity]: { entity_id: entity, ...state } },
    entities,
    callService: () => {},
  };
};

give(scenario.states[0]);
const before = Object.fromEntries(scenario.watch.map((s) => [s, card._body.find(s)]));
if (scenario.slide) {
  const slider = card._body.find("[data-slider]");
  slider.value = "33";
  const event = { target: { closest: (sel) => (sel === "[data-slider]" ? slider : null) } };
  (card._body.listeners.input || []).forEach((fn) => fn(event));
}
scenario.states.slice(1).forEach(give);

const slider = card._body.find("[data-slider]");
process.stdout.write(
  JSON.stringify({
    kept: Object.fromEntries(
      scenario.watch.map((s) => [s, before[s] !== null && before[s] === card._body.find(s)])
    ),
    html: card._body.innerHTML,
    slider: slider ? slider.value : null,
    scans,
  })
);
